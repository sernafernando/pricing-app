"""Asking ARCA for the own tax registry: at night for the active partners, and when a customer's card is opened.

Both obey the switch (`PartnerTaxConfig.enabled`, OFF by default), store the answer (`registry`) and bring the review
list up to date (`review`). Neither changes an IVA condition, and no database session is open while ARCA answers.

Night (`run_night`, called every few minutes by the `padron.arca` worker job): the first run of the night marks the
CUITs of the active partners and compares every one of them with what is stored now, without asking ARCA; then each run
asks for the next ones that are due. Progress is the row itself (`checked_at`), so a stopped run resumes where it was.
A CUIT ARCA did not answer waits `RETRY_NIGHT`; `FAILURES_TO_STOP` failures in a row end the run.

Active (owner's proposal, 90 days): a customer with a sales document, a supplier with a purchase document or a purchase
order in Pricing. Logs carry counts and customer ids only, never a CUIT.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import get_background_db
from app.core.logging import get_logger
from app.models.commercial_transaction import CommercialTransaction
from app.models.odoo_cliente import OdooCliente
from app.models.partner_tax_status import SOURCE_CUSTOMER_CARD, SOURCE_NIGHTLY, PartnerTaxStatus
from app.models.pedido_compra import PedidoCompra
from app.models.proveedor import Proveedor
from app.models.tb_customer import TBCustomer
from app.services import clientes_condicion_iva as corrector
from app.services.afip_service import AfipService, AfipServiceError
from app.services.partner_tax import registry, review

logger = get_logger(__name__)

OpenSession = Callable[[], AbstractContextManager[Session]]

# Sales documents in GBP: invoices, credit notes, receipts and delivery notes (padron-propio-diseno.md §5).
SALES_DF_IDS = (105, 132)

# Both count from `attempted_at`, which the night and the card share: a CUIT whose card failed after 18:00 waits for
# the next night, which is harmless.
RETRY_NIGHT = timedelta(hours=12)
RETRY_CARD = timedelta(hours=1)
FAILURES_TO_STOP = 3
# Wait between two calls to ARCA.
PAUSE_SECONDS = 0.1
# CUITs read per run: more than a run has time for.
RUN_LIMIT = 200
MARK_BATCH = 500


@dataclass
class NightSummary:
    marked: Optional[int] = None  # active CUITs marked, only on the first run of the night
    asked: int = 0
    failed: int = 0
    pending: int = 0
    arca_down: bool = False


def active_numbers(db: Session, *, today: date, active_days: int) -> dict[str, set[str]]:
    """The CUITs of the partners with movement in the last `active_days` days, each with how it is written. A
    document that is not a CUIT ARCA can be asked for is left out, whatever type it was loaded with."""
    since = datetime.combine(today - timedelta(days=active_days), datetime.min.time())
    customers = (
        select(TBCustomer.cust_taxnumber, OdooCliente.documento)
        .select_from(TBCustomer)
        .outerjoin(OdooCliente, OdooCliente.pricing_cust_id == TBCustomer.cust_id)
        .join(
            CommercialTransaction,
            (CommercialTransaction.cust_id == TBCustomer.cust_id)
            & (CommercialTransaction.comp_id == TBCustomer.comp_id),
        )
        .where(
            TBCustomer.comp_id == corrector.COMP_ID,
            CommercialTransaction.ct_date >= since,
            CommercialTransaction.df_id.between(*SALES_DF_IDS),
        )
        .distinct()
    )
    purchases = select(CommercialTransaction.supp_id).where(
        CommercialTransaction.comp_id == corrector.COMP_ID,
        CommercialTransaction.ct_date >= since,
        CommercialTransaction.supp_id.is_not(None),
    )
    orders = select(PedidoCompra.proveedor_id).where(PedidoCompra.created_at >= since)
    suppliers = select(Proveedor.cuit).where(
        Proveedor.activo.is_(True),
        Proveedor.cuit.is_not(None),
        or_(Proveedor.supp_id.in_(purchases), Proveedor.id.in_(orders)),
    )
    found: dict[str, set[str]] = {}
    # A customer's is GBP's, else our record's, as `clientes_condicion_iva.candidatos` reads it.
    of_customers = [in_gbp if re.search(r"[0-9]", in_gbp or "") else ours for in_gbp, ours in db.execute(customers)]
    for number in [*of_customers, *db.scalars(suppliers)]:
        cuit = registry.normalize_cuit(number)
        if cuit:
            found.setdefault(cuit, set()).add(number)
    return found


def mark_active(db: Session, *, today: date, active_days: int, now: datetime) -> int:
    """Mark tonight's CUITs and compare them, and every CUIT already in the review list, with what is stored now: a
    condition changed since ARCA answered enters or leaves the list without asking again."""
    numbers = active_numbers(db, today=today, active_days=active_days)
    cuits = sorted(numbers)
    for start in range(0, len(cuits), MARK_BATCH):
        batch = cuits[start : start + MARK_BATCH]
        registry.ensure_rows(db, batch)
        db.execute(
            update(PartnerTaxStatus)
            .where(PartnerTaxStatus.cuit.in_(batch))
            .values(active_on=today)
            .execution_options(synchronize_session=False)
        )
    review.compare(db, {*cuits, *review.reviewed_cuits(db)}, now=now, written_as=numbers)
    return len(cuits)


def _due(ttl: timedelta, retry: timedelta, now: datetime) -> tuple:
    return (
        or_(PartnerTaxStatus.checked_at.is_(None), PartnerTaxStatus.checked_at <= now - ttl),
        or_(PartnerTaxStatus.attempted_at.is_(None), PartnerTaxStatus.attempted_at <= now - retry),
    )


def _tonight(config: registry.Config, today: date, now: datetime) -> tuple:
    return (PartnerTaxStatus.active_on == today, *_due(config.ttl, RETRY_NIGHT, now))


async def _ask(cuit: str, afip: Optional[corrector.ConsultaPadron], now: datetime) -> corrector.Respuesta:
    """One ARCA question through the corrector's own `consultar` (timeout, unknown person vs outage)."""
    return await corrector.consultar(
        corrector.Candidato(
            cust_id=0, documento_tipo="CUIT", documento=cuit, condicion_fiscal=None, verificada_el=None
        ),
        afip,
        now,
    )


def _store(open_session: OpenSession, cuit: str, answer: corrector.Respuesta, *, source: str, now: datetime) -> bool:
    """Store one answer and compare its partners, in its own transaction. False when ARCA did not answer."""
    with open_session() as db:
        if answer.persona is not None:
            registry.record_answer(db, cuit, answer.persona, source=source, now=now)
        elif answer.resultado == corrector.SIN_PERSONA_ARCA:
            registry.record_unknown_person(db, cuit, source=source, now=now)
        else:
            registry.record_error(db, cuit, now=now)
            db.commit()
            return False
        review.compare(db, [cuit], now=now)
        db.commit()
        return True


def _store_failure(open_session: OpenSession, cuit: str, now: datetime, error: str) -> None:
    with open_session() as db:
        registry.record_error(db, cuit, now=now, error=error)
        db.commit()


async def _refresh_one(
    open_session: OpenSession, cuit: str, afip: Optional[corrector.ConsultaPadron], *, source: str, now: datetime
) -> bool:
    """Ask and store one CUIT. An answer that cannot be processed counts as a failure of that CUIT only; with the
    database down, stamping it raises too."""
    try:
        answer = await _ask(cuit, afip, now)
        return await run_in_threadpool(_store, open_session, cuit, answer, source=source, now=now)
    except registry.STORE_ERRORS as error:
        logger.warning("padron.arca: an answer could not be processed (%s)", type(error).__name__)
        # Our own database failing is not ARCA answering something odd: the stored code tells them apart.
        code = registry.ERROR_STORING if isinstance(error, SQLAlchemyError) else registry.ERROR_INVALID_ANSWER
        await run_in_threadpool(_store_failure, open_session, cuit, now, code)
        return False


async def run_night(
    open_session: OpenSession,
    *,
    today: date,
    keep_going: Callable[[], bool],
    afip: Optional[corrector.ConsultaPadron] = None,
    now: Optional[datetime] = None,
) -> Optional[NightSummary]:
    """One bounded run. None with the switch off. `keep_going` is asked before every call to ARCA."""
    started = now or datetime.now(UTC)
    summary = NightSummary()
    with open_session() as db:
        config = registry.read_config(db)
        if not config.enabled:
            return None
        if db.scalar(select(PartnerTaxStatus.cuit).where(PartnerTaxStatus.active_on == today).limit(1)) is None:
            summary.marked = mark_active(db, today=today, active_days=config.active_days, now=started)
            db.commit()
        due = _tonight(config, today, started)
        batch = list(
            db.scalars(
                select(PartnerTaxStatus.cuit)
                .where(*due)
                # Last asked, last served: a CUIT that keeps failing never holds up the ones after it.
                .order_by(PartnerTaxStatus.attempted_at.asc().nulls_first(), PartnerTaxStatus.cuit)
                .limit(RUN_LIMIT)
            )
        )
    if batch and afip is None:
        try:
            afip = AfipService()  # once per run: it rebuilds the certificate from settings
        except AfipServiceError as error:
            logger.warning("padron.arca: AFIP not usable (%s)", error.message)
            summary.arca_down, summary.pending = True, len(batch)
            return summary

    in_a_row = 0
    for cuit in batch:
        if not keep_going():
            break
        summary.asked += 1
        if await _refresh_one(open_session, cuit, afip, source=SOURCE_NIGHTLY, now=now or datetime.now(UTC)):
            in_a_row = 0
        else:
            summary.failed += 1
            in_a_row += 1
            if in_a_row >= FAILURES_TO_STOP:
                summary.arca_down = True
                break
        await asyncio.sleep(PAUSE_SECONDS)

    with open_session() as db:
        summary.pending = db.scalar(select(func.count()).select_from(PartnerTaxStatus).where(*due)) or 0
    return summary


def card_cuit_due(db: Session, cust_id: int, *, now: Optional[datetime] = None) -> Optional[str]:
    """The CUIT to refresh because its customer's card was opened, or None: switch off, not a CUIT, recent answer, or
    ARCA failed for it in the last hour."""
    config = registry.read_config(db)
    if not config.enabled:
        return None
    customer = corrector.candidatos(db, [cust_id]).get(cust_id)
    cuit = registry.normalize_cuit(customer.documento) if customer else None
    if cuit is None:
        return None
    row = db.get(PartnerTaxStatus, cuit)
    now = now or datetime.now(UTC)
    if row is not None:
        checked, attempted = registry.as_utc(row.checked_at), registry.as_utc(row.attempted_at)
        if (checked and checked > now - config.ttl) or (attempted and attempted > now - RETRY_CARD):
            return None
    return cuit


async def refresh_from_card(cust_id: int, cuit: str) -> None:
    """Background task of the customer's card, after its response. ARCA failing only leaves the known data as it is."""
    try:
        stored = await _refresh_one(get_background_db, cuit, None, source=SOURCE_CUSTOMER_CARD, now=datetime.now(UTC))
    except SQLAlchemyError as error:
        # The class only: a database error's text can carry the CUIT.
        logger.warning("padron.arca: card of cust_id=%s not stored (%s)", cust_id, type(error).__name__)
        return
    logger.info("padron.arca: card of cust_id=%s, answer stored=%s", cust_id, stored)
