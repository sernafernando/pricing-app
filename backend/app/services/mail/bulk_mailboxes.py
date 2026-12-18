"""Mail bulk mailbox load (handoffs/mail-buzones-carga-masiva-tarea.md, S1-S5).

The owner keeps the company mailboxes in a Sheet with the columns Cuenta, Mail, <server> and PW. Rows pasted from it
(tab-separated) or a CSV are read by header, in any order and with extra columns. Each row becomes a mailbox:

- address = Mail, display name = Cuenta (the address's local part when blank), login user = the address;
- the IMAP/SMTP servers come from the address's domain in Mail Dominios; the server column is ignored;
- the password = PW, encrypted like a mailbox loaded by hand (`buzones.crear`).

`check` flags what cannot be created (invalid email, existing address, repeated in the list, missing password,
domain not configured); `create` creates the rest, each row on its own commit, unassigned. No password is ever part of
a result.
"""

from __future__ import annotations

import csv
import io
import logging
import unicodedata
from dataclasses import dataclass
from typing import Literal, Optional

from email_validator import EmailNotValidError, validate_email
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon
from app.models.mail_dominio import MailDominio
from app.services.mail import buzones

logger = logging.getLogger(__name__)

MAX_ROWS = 500
MAX_NAME = 100

Reason = Literal[
    "invalid_email",
    "address_exists",
    "repeated_in_list",
    "missing_password",
    "unknown_domain",
    "name_too_long",
    "save_failed",
]
Status = Literal["ready", "created", "skipped"]

# A header names a column by any of these (accents and case ignored).
HEADERS = {
    "name": ("cuenta", "nombre"),
    "address": ("mail", "email", "e-mail", "correo", "direccion"),
    "password": ("pw", "password", "contrasena", "clave"),
}
REQUIRED = {"address": "Mail", "password": "PW"}


class InvalidSheet(ValueError):
    """The text has no header with the required columns, or too many rows. The message is the user's."""


@dataclass
class Row:
    line: int
    address: str
    name: str
    password: str  # never part of a result: `public()` leaves it out
    status: Status = "ready"
    reason: Optional[Reason] = None

    def public(self) -> dict:
        return {
            "line": self.line,
            "address": self.address,
            "name": self.name,
            "status": self.status,
            "reason": self.reason,
        }


def _key(header: str) -> str:
    plain = unicodedata.normalize("NFKD", header).encode("ascii", "ignore").decode()
    return plain.strip().lower()


def _delimiter(first_line: str) -> str:
    if "\t" in first_line:
        return "\t"
    return ";" if first_line.count(";") > first_line.count(",") else ","


def parse(text: str) -> list[Row]:
    """The sheet's rows, by header. Blank lines are skipped; `line` is the row's line number in the text."""
    text = text.lstrip("﻿")
    lines = text.splitlines()
    first = next((line for line in lines if line.strip()), "")
    if not first:
        raise InvalidSheet("No hay filas para cargar")
    reader = csv.reader(io.StringIO(text), delimiter=_delimiter(first))
    columns: Optional[dict[str, int]] = None
    rows: list[Row] = []
    for cells in reader:
        if not any(cell.strip() for cell in cells):
            continue
        if columns is None:
            keys = [_key(cell) for cell in cells]
            columns = {
                field: next(i for i, key in enumerate(keys) if key in aliases)
                for field, aliases in HEADERS.items()
                if any(key in aliases for key in keys)
            }
            missing = [label for field, label in REQUIRED.items() if field not in columns]
            if missing:
                raise InvalidSheet(f"Falta la columna {' y '.join(missing)} en el encabezado")
            continue

        def cell(field: str, cells: list[str] = cells) -> str:
            index = columns.get(field)
            return cells[index] if index is not None and index < len(cells) else ""

        address = cell("address").strip()
        name = cell("name").strip() or address.split("@")[0]
        rows.append(Row(line=reader.line_num, address=address, name=name, password=cell("password")))
        if len(rows) > MAX_ROWS:
            raise InvalidSheet(f"Hasta {MAX_ROWS} filas por carga")
    if not rows:
        raise InvalidSheet("No hay filas para cargar")
    return rows


def _domains(db: Session) -> dict[str, MailDominio]:
    return {d.dominio: d for d in db.query(MailDominio).all()}


def _flag(db: Session, rows: list[Row], domains: dict[str, MailDominio]) -> None:
    existing = {direccion for (direccion,) in db.query(MailBuzon.direccion).all()}
    seen: set[str] = set()
    for row in rows:
        try:
            validate_email(row.address, check_deliverability=False)
        except EmailNotValidError:
            row.status, row.reason = "skipped", "invalid_email"
            continue
        row.address = buzones.normalizar(row.address)
        if row.address in seen:
            row.status, row.reason = "skipped", "repeated_in_list"
            continue
        seen.add(row.address)
        if row.address in existing:
            row.status, row.reason = "skipped", "address_exists"
        elif not row.password.strip():
            row.status, row.reason = "skipped", "missing_password"
        elif row.address.rsplit("@", 1)[1] not in domains:
            row.status, row.reason = "skipped", "unknown_domain"
        elif len(row.name) > MAX_NAME:
            row.status, row.reason = "skipped", "name_too_long"


def check(db: Session, text: str) -> list[Row]:
    """The preview (S3): every row with its status; nothing is stored."""
    rows = parse(text)
    _flag(db, rows, _domains(db))
    return rows


def create(db: Session, text: str, who: int) -> list[Row]:
    """S4: the rows `check` lets through are created, each on its own (a failing row never undoes another), unassigned
    (S5). Raises `SecretosNoConfigurados` before anything is stored when the encryption keys are missing."""
    cifrador_mail()  # fails fast with no key configured: nothing is checked or stored
    domains = _domains(db)
    rows = parse(text)
    _flag(db, rows, domains)
    for row in rows:
        if row.status != "ready":
            continue
        domain = domains[row.address.rsplit("@", 1)[1]]
        datos = {
            "direccion": row.address,
            "nombre": row.name,
            "imap_host": domain.imap_host,
            "imap_puerto": domain.imap_puerto,
            "smtp_host": domain.smtp_host,
            "smtp_puerto": domain.smtp_puerto,
            "usuario": row.address,
            "password": row.password,
        }
        try:
            buzones.crear(db, datos, who)
        except buzones.DireccionDuplicada:  # saved by someone else since the check
            row.status, row.reason = "skipped", "address_exists"
            continue
        except SQLAlchemyError as e:  # this row only: the ones before it are committed, the ones after still run
            db.rollback()
            logger.warning("bulk mailbox load: row %s not saved (%s)", row.line, type(e).__name__)
            row.status, row.reason = "skipped", "save_failed"
            continue
        row.status = "created"
    return rows
