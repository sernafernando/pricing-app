"""ARCA's last answer per CUIT (`partner_tax_status`), and the job's switch and periods (`partner_tax_config`).

Every path that gets an answer from ARCA stores it here. Nothing here commits, except `save_config`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.partner_tax_status import (
    CONFIG_ID,
    CUSTOMER,
    DEFAULT_ACTIVE_DAYS,
    DEFAULT_TTL_DAYS,
    MAX_DAYS,
    PartnerTaxConfig,
    PartnerTaxReview,
    PartnerTaxStatus,
)
from app.services.afip_service import IMPUESTO_MONOTRIBUTO, AfipService, validar_cuit

logger = get_logger(__name__)

# What storing an answer can raise: the database, or an answer with an unexpected shape.
STORE_ERRORS = (SQLAlchemyError, TypeError, ValueError, KeyError, AttributeError)

# `last_error` / `vat_reason` when ARCA did not answer, or does not know the CUIT.
ERROR_ARCA = "error_arca"
ERROR_INVALID_ANSWER = "respuesta_invalida"
ERROR_STORING = "error_guardado"
REASON_UNKNOWN_PERSON = "ARCA no conoce este CUIT"

# Prefixes of a real person or company. Foreign country CUITs (50, 51, 55) and fillers such as 00000000000, which pass
# the check digit, are not in the registry.
_PREFIXES = frozenset({"20", "23", "24", "25", "26", "27", "30", "33", "34"})


@dataclass(frozen=True)
class Config:
    enabled: bool = False
    ttl_days: int = DEFAULT_TTL_DAYS
    active_days: int = DEFAULT_ACTIVE_DAYS
    updated_at: Optional[datetime] = None
    updated_by_id: Optional[int] = None

    @property
    def ttl(self) -> timedelta:
        return timedelta(days=self.ttl_days)


def as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """A stored timestamp as aware UTC (SQLite, in unit tests, hands them back naive)."""
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


def read_config(db: Session) -> Config:
    """The saved switch and periods; OFF with the default periods when there is no row."""
    row = db.get(PartnerTaxConfig, CONFIG_ID, populate_existing=True)
    if row is None:
        return Config()
    return Config(
        enabled=bool(row.enabled),
        ttl_days=row.ttl_days,
        active_days=row.active_days,
        updated_at=as_utc(row.updated_at),
        updated_by_id=row.updated_by_id,
    )


def save_config(
    db: Session, *, user_id: Optional[int], enabled: bool, ttl_days: int, active_days: int, now: datetime
) -> Config:
    """Save the switch and periods with who changed them, and commit."""
    if not (1 <= ttl_days <= MAX_DAYS and 1 <= active_days <= MAX_DAYS):
        raise ValueError(f"Los plazos van de 1 a {MAX_DAYS} días.")
    row = db.get(PartnerTaxConfig, CONFIG_ID)
    if row is None:
        row = PartnerTaxConfig(id=CONFIG_ID)
        db.add(row)
    row.enabled, row.ttl_days, row.active_days = enabled, ttl_days, active_days
    row.updated_by_id, row.updated_at = user_id, now
    db.commit()
    return read_config(db)


def normalize_cuit(value: Optional[str]) -> Optional[str]:
    """The 11 digits of a CUIT ARCA can be asked for, or None. The document type is not looked at: GBP holds CUITs
    loaded under other types, and other documents under CUIT."""
    digits = re.sub(r"[^0-9]", "", value or "")
    return digits if len(digits) == 11 and digits[:2] in _PREFIXES and validar_cuit(digits) else None


@contextmanager
def best_effort(db: Session, what: str) -> Iterator[None]:
    """For the flows that use the registry as a side effect: a failure undoes only this block (a savepoint),
    never the caller's own work. Logs the class only, since a database error's text can carry a CUIT; `what`
    says which step was skipped."""
    try:
        with db.begin_nested():
            yield
    except STORE_ERRORS as error:
        logger.warning("partner_tax: %s was skipped (%s)", what, type(error).__name__)


def ensure_rows(db: Session, cuits: list[str]) -> None:
    """Create the missing rows. Two processes can store the same CUIT at once: the insert never raises, so it cannot
    break the caller's transaction."""
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(insert(PartnerTaxStatus).values([{"cuit": c} for c in cuits]).on_conflict_do_nothing())


def _row(db: Session, cuit: str) -> PartnerTaxStatus:
    row = db.get(PartnerTaxStatus, cuit)
    if row is None:
        ensure_rows(db, [cuit])
        row = db.get(PartnerTaxStatus, cuit)
    return row


def _cut(value: Any, column: str) -> Optional[str]:
    return str(value)[: PartnerTaxStatus.__table__.c[column].type.length] if value else None


def _monotributo_category(persona: dict[str, Any]) -> Optional[str]:
    for category in persona.get("categoria") or []:
        if category.get("idImpuesto") == IMPUESTO_MONOTRIBUTO:
            return _cut(category.get("descripcionCategoria"), "monotributo_category")
    return None


def record_error(db: Session, cuit: Optional[str], *, now: datetime, error: str = ERROR_ARCA) -> None:
    """ARCA did not answer: the last known data stays, only the attempt is stamped."""
    normalized = normalize_cuit(cuit)
    if normalized is None:
        return
    row = _row(db, normalized)
    row.attempted_at, row.last_error = now, _cut(error, "last_error")
    db.flush()


def record_unknown_person(db: Session, cuit: Optional[str], *, source: str, now: datetime) -> None:
    """ARCA answered that it does not know the CUIT: an answer, not a failure."""
    _record(db, cuit, source=source, now=now, vat_reason=REASON_UNKNOWN_PERSON)


def record_answer(db: Session, cuit: Optional[str], persona: dict[str, Any], *, source: str, now: datetime) -> None:
    """Store what ARCA answered (`AfipService.get_persona`). An answer whose Constancia failed carries no taxes, so it
    counts as a failed attempt and never erases a known condition."""
    if persona.get("constanciaError"):
        record_error(db, cuit, now=now)
        return
    condition, reason = AfipService.derivar_condicion_iva(persona)
    _record(
        db,
        cuit,
        source=source,
        now=now,
        vat_condition=_cut(condition, "vat_condition"),
        vat_reason=_cut(reason, "vat_reason"),
        income_tax=AfipService.extraer_inscripto_ganancias(persona) if "impuesto" in persona else None,
        monotributo_category=_monotributo_category(persona),
        key_status=_cut(persona.get("estadoClave"), "key_status"),
    )


def _record(
    db: Session,
    cuit: Optional[str],
    *,
    source: str,
    now: datetime,
    vat_condition: Optional[str] = None,
    vat_reason: Optional[str] = None,
    income_tax: Optional[bool] = None,
    monotributo_category: Optional[str] = None,
    key_status: Optional[str] = None,
) -> None:
    normalized = normalize_cuit(cuit)
    if normalized is None:
        return
    row = _row(db, normalized)
    row.vat_condition, row.vat_reason = vat_condition, vat_reason
    row.income_tax, row.monotributo_category, row.key_status = income_tax, monotributo_category, key_status
    row.source, row.checked_at, row.attempted_at, row.last_error = source, now, now, None
    db.flush()


def close_for_customer(db: Session, cust_id: int) -> None:
    """The AFIP corrector just made this customer agree with ARCA: its row leaves the list."""
    db.execute(
        delete(PartnerTaxReview).where(
            PartnerTaxReview.partner_type == CUSTOMER, PartnerTaxReview.partner_id == cust_id
        )
    )
