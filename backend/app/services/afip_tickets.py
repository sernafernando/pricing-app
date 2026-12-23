"""The shared copy of ARCA's access tickets (`afip_access_tickets`), encrypted with `AFIP_CREDENTIALS_KEYS`.

`AfipService` keeps its in-memory ticket and comes here on a miss, before asking WSAA for a new one. Best effort: with
no key, or with the database down, each process works alone as before. Nothing here logs a ticket, and an error is
logged by its class only.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import get_background_db
from app.core.logging import get_logger
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados, cifrador_afip
from app.models.afip_ticket import AfipAccessTicket

logger = get_logger(__name__)

# (token, sign, expiration)
Ticket = tuple[str, str, datetime]


def _cert_id(cert_pem: str) -> str:
    """The certificate a ticket belongs to: a renewed one never uses the old one's."""
    return hashlib.sha256(cert_pem.encode()).hexdigest()


def _read(environment: str, wsid: str, cert_pem: str) -> Optional[Ticket]:
    cipher = cifrador_afip()
    with get_background_db() as db:
        row = db.get(AfipAccessTicket, (environment, wsid, _cert_id(cert_pem)), populate_existing=True)
        if row is None:
            return None
        encrypted, expires_at = row.ticket_encrypted, row.expires_at
    if expires_at.tzinfo is None:  # SQLite, in unit tests
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= datetime.now(UTC):
        return None
    ticket = json.loads(cipher.descifrar(encrypted))
    return ticket["token"], ticket["sign"], expires_at


def _write(environment: str, wsid: str, cert_pem: str, ticket: Ticket) -> None:
    token, sign, expires_at = ticket
    values = {
        "ticket_encrypted": cifrador_afip().cifrar(json.dumps({"token": token, "sign": sign})),
        "expires_at": expires_at,
        "updated_at": datetime.now(UTC),
    }
    with get_background_db() as db:
        insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
        db.execute(
            insert(AfipAccessTicket)
            .values(environment=environment, wsid=wsid, cert_sha256=_cert_id(cert_pem), **values)
            .on_conflict_do_update(index_elements=["environment", "wsid", "cert_sha256"], set_=values)
        )


async def load(environment: str, wsid: str, cert_pem: str) -> Optional[Ticket]:
    """The valid ticket another process stored, or None."""
    if not settings.AFIP_CREDENTIALS_KEYS:
        return None
    try:
        return await run_in_threadpool(_read, environment, wsid, cert_pem)
    except (SQLAlchemyError, SecretosNoConfigurados, SecretoIlegible) as error:
        logger.warning("AFIP: shared ticket of %s not readable (%s)", wsid, type(error).__name__)
        return None


async def save(environment: str, wsid: str, cert_pem: str, ticket: Ticket) -> None:
    """Share a ticket WSAA just gave. A failure is only logged: this process already has its own."""
    if not settings.AFIP_CREDENTIALS_KEYS:
        logger.warning("AFIP: AFIP_CREDENTIALS_KEYS is not set, the ticket of %s is not shared", wsid)
        return
    try:
        await run_in_threadpool(_write, environment, wsid, cert_pem, ticket)
    except (SQLAlchemyError, SecretosNoConfigurados) as error:
        logger.warning("AFIP: the ticket of %s could not be shared (%s)", wsid, type(error).__name__)
