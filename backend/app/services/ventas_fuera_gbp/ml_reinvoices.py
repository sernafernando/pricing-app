"""A Mercado Libre sale invoiced, credited in full and invoiced again to somebody else's name: the new invoice carries no
Mercado Libre data, so por fuera loads it and the sale counted twice (owner 30/12: "si la venta de ml tiene nota de
credito no debería contar o no debería contar la refacturación por fuera"). One of the two counts: the Mercado Libre
sale, which has the real fees, shipping and coupons; the new invoice stays in Operaciones por Fuera without adding.

THE one rule, for every reader (`vigencia.cuenta_en_metricas` leaves out what `counted_in_ml` marks):

- A case is three GBP documents: the invoice of a Mercado Libre sale, a later credit note of that customer for the same
  total, and a later invoice (up to 30 days) with no Mercado Libre data. The new one is of the same customer, of one with
  the same document, or of one with the buyer's exact document. One of the very next documents after the note
  (`NEXT_DOCUMENTS`: GBP numbers what is issued in one go in a row) is also a case with another customer or another
  total, though never a firm one.
- FIRM only with the same total, up to 7 days after the note, a single candidate each way and no order of its own. Every
  other case keeps adding and carries the reason it is doubtful, for a person to decide.
- A note that por fuera already has lowers it there: not a case, and the invoice that follows it replaces that one.
- `counted_in_ml` while Mercado Libre counts ANY order of the sale, as Métricas does (`ml_daily_metrics.sales`), and its
  money was not given back. When every order is cancelled or returned the new invoice counts again, so the two never
  leave the figures together. Neither do they when por fuera has a note of the new invoice and nothing that
  replaces it: the invoice and its note cancel out there.

`sync` runs with each load (every 5 minutes): it looks for the cases of the loaded dates and refreshes `counted_in_ml` of
every case, whatever its date. A change queues the invoice's lines, so sell in and sell out follow.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable, Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.commercial_transaction import CommercialTransaction
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.mercadolibre_user_data import MercadoLibreUserData
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentOps
from app.models.tb_customer import TBCustomer
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.scripts.agregar_metricas_fuera_ml import CLIENTES_EXCLUIDOS
from app.services.ml_daily_metrics.sales import _is_a_sale
from app.services.sell.queue import enqueue_fuera_operations
from app.services.tn_clientes_match import doc_key
from app.services.ventas_fuera_gbp.canales import DF_SERIES_ML, canales
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_GBP

logger = logging.getLogger(__name__)

COMP_ID = 1
INVOICE, NOTE = 1, 3  # `sd_id`
SAME_TOTAL = Decimal(1)  # the notes are rounded
FIRM_DAYS, MAX_DAYS = timedelta(days=7), timedelta(days=30)
NEXT_DOCUMENTS = 3  # the note's own number and a couple issued meanwhile by somebody else
# Why a case is doubtful.
OTHER_CUSTOMER, OTHER_TOTAL, SEVERAL, OWN_ORDER, LATE = (
    "other_customer", "other_total", "several_candidates", "own_order", "late",
)  # fmt: skip


@dataclass(eq=False)
class _Doc:
    ct: int
    kind: int
    customer: int
    day: date
    total: Decimal
    order: Optional[int]
    of_ml: bool  # by its own `mlo_id` or its series


@dataclass(eq=False)
class _Case:
    invoice: _Doc
    note: _Doc
    new: _Doc
    orders: list[str] = field(default_factory=list)
    doubt: Optional[str] = None

    def stored(self) -> dict[str, Any]:
        return {"orders": self.orders, "invoice": self.invoice.ct, "note": self.note.ct, "doubt": self.doubt}


def _documents(db: Session, *conditions: Any) -> list[_Doc]:
    T = CommercialTransaction
    rows = db.execute(
        select(T.ct_transaction, T.sd_id, T.cust_id, T.ct_date, T.ct_total, T.ct_soh_id, T.mlo_id, T.df_id).where(
            T.comp_id == COMP_ID,
            T.borrado_en_gbp_at.is_(None),
            func.coalesce(T.ct_isCancelled, False).is_(False),
            func.abs(T.ct_total) > SAME_TOTAL,
            T.cust_id.not_in(CLIENTES_EXCLUIDOS),
            T.ct_date.is_not(None),
            *conditions,
        )
    )
    return [
        # GBP writes -1 for "no order" and "no sale".
        _Doc(
            ct=r.ct_transaction,
            kind=r.sd_id,
            customer=r.cust_id,
            day=r.ct_date.date(),
            total=abs(r.ct_total),
            order=r.ct_soh_id if (r.ct_soh_id or 0) > 0 else None,
            of_ml=(r.mlo_id or 0) > 0 or r.df_id in DF_SERIES_ML,
        )
        for r in rows
    ]


def _dated(since: date, until: date) -> Any:
    return and_(CommercialTransaction.ct_date >= since, CommercialTransaction.ct_date < until + timedelta(days=1))


def _same_total(a: _Doc, b: _Doc) -> bool:
    return abs(a.total - b.total) <= SAME_TOTAL


def _may_repeat(note: _Doc, new: _Doc) -> bool:
    return (
        new.ct > note.ct
        and note.day <= new.day <= note.day + MAX_DAYS
        and (_same_total(note, new) or new.ct - note.ct <= NEXT_DOCUMENTS)
    )


def find(db: Session, since: date, until: date) -> dict[int, _Case]:
    """The case of each GBP invoice of por fuera dated `since`..`until` that has one, by `ct_transaction`. Reads only."""
    T, OP = CommercialTransaction, VentaFueraOperacion
    loaded = set(
        db.scalars(
            select(OP.ct_transaction).where(
                OP.origen == ORIGEN_GBP, OP.tipo == "Fc", OP.fecha.between(since, until), OP.ct_transaction.is_not(None)
            )
        )
    )
    news = [d for d in _documents(db, T.ct_transaction.in_(loaded), T.sd_id == INVOICE) if not d.of_ml]
    if not news:
        return {}
    notes = _documents(db, T.sd_id == NOTE, _dated(min(d.day for d in news) - MAX_DAYS, max(d.day for d in news)))
    notes = [n for n in notes if any(_may_repeat(n, d) for d in news)]
    if not notes:
        return {}
    in_fuera = set(db.scalars(select(OP.ct_transaction).where(OP.ct_transaction.in_([n.ct for n in notes]))))
    own_notes = [n for n in notes if n.ct in in_fuera]
    notes = [n for n in notes if n.ct not in in_fuera]

    # What each note credits: any invoice of its customer and total, of Mercado Libre or not.
    credited: dict[int, list[_Doc]] = defaultdict(list)
    if not notes:
        return {}
    same_totals = [func.abs(T.ct_total).between(n.total - SAME_TOTAL, n.total + SAME_TOTAL) for n in notes]
    before = _documents(
        db,
        T.sd_id == INVOICE,
        T.cust_id.in_({n.customer for n in notes}),
        T.ct_transaction < max(n.ct for n in notes),
        or_(*same_totals),
    )
    for n in notes:
        credited[n.ct] = [
            d for d in before if d.customer == n.customer and d.ct < n.ct and d.day <= n.day and _same_total(d, n)
        ]
    links = canales(db, [d.ct for docs in credited.values() for d in docs])
    orders = {ct: sorted(o for o in c.ordenes if o.isdigit()) for ct, c in links.items()}
    notes = [n for n in notes if any(orders[d.ct] for d in credited[n.ct])]
    if not notes:
        return {}

    # Every later invoice that may repeat it, also those por fuera leaves out: they make the case doubtful.
    totals = or_(
        *same_totals,
        T.ct_transaction.in_({n.ct + i for n in notes for i in range(1, NEXT_DOCUMENTS + 1)}),
    )
    period = _dated(min(n.day for n in notes), max(n.day for n in notes) + MAX_DAYS)
    later = [d for d in _documents(db, T.sd_id == INVOICE, period, totals) if not d.of_ml]
    later_links = canales(db, [d.ct for d in later])
    later = [d for d in later if not later_links[d.ct].ordenes]

    customers = {d.customer for d in [*notes, *later]}
    documents = {
        cust: doc_key(number)
        for cust, number in db.execute(
            select(TBCustomer.cust_id, TBCustomer.cust_taxnumber).where(
                TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(customers)
            )
        )
    }
    buyers = _buyers(db, {o for n in notes for d in credited[n.ct] for o in orders[d.ct]})

    cases: list[_Case] = []
    for n in notes:
        for old in credited[n.ct]:
            theirs = {documents.get(old.customer), *(buyers.get(o) for o in orders[old.ct])} - {None}
            for new in later:
                if not _may_repeat(n, new):
                    continue
                if any(o.customer == new.customer and n.ct < o.ct < new.ct and _same_total(o, new) for o in own_notes):
                    continue  # it replaces the invoice that note of por fuera credits
                same_person = new.customer == old.customer or documents.get(new.customer) in theirs
                if not same_person and not (_same_total(n, new) and new.ct - n.ct <= NEXT_DOCUMENTS):
                    continue
                case = _Case(old, n, new, orders[old.ct])
                if not same_person:
                    case.doubt = OTHER_CUSTOMER
                elif not _same_total(n, new):
                    case.doubt = OTHER_TOTAL
                elif new.order is not None and new.order != old.order:
                    case.doubt = OWN_ORDER
                elif new.day - n.day > FIRM_DAYS:
                    case.doubt = LATE
                cases.append(case)
    return _single(cases, loaded)


def _single(cases: list[_Case], loaded: set[int]) -> dict[int, _Case]:
    """One case per loaded invoice, the most certain; doubtful when its invoice, its note or itself is in another one."""
    seen: dict[tuple[str, int], int] = defaultdict(int)
    for c in cases:
        for key in (("old", c.invoice.ct), ("note", c.note.ct), ("new", c.new.ct)):
            seen[key] += 1
    found: dict[int, _Case] = {}
    for c in sorted(cases, key=lambda c: (c.doubt is not None, -c.note.ct, -c.invoice.ct)):
        # The invoice credited may be one that is not of Mercado Libre: it only makes the others doubtful.
        if c.new.ct not in loaded or c.new.ct in found or not c.orders:
            continue
        if c.doubt is None and max(seen["old", c.invoice.ct], seen["note", c.note.ct], seen["new", c.new.ct]) > 1:
            c.doubt = SEVERAL
        found[c.new.ct] = c
    return found


def _buyers(db: Session, orders: Iterable[str]) -> dict[str, Any]:
    H, U = MercadoLibreOrderHeader, MercadoLibreUserData
    rows = db.execute(
        select(H.mlorder_id, U.billing_doc_number, U.identification_number)
        .join(U, U.mluser_id == H.mluser_id)
        .where(H.comp_id == COMP_ID, H.mlorder_id.in_(set(orders)))
    )
    return {str(r.mlorder_id).strip(): doc_key(r.billing_doc_number or r.identification_number) for r in rows}


def orders_that_count(db: Session, orders: Iterable[str]) -> set[str]:
    """Which of these orders Mercado Libre's side of Métricas counts (`_is_a_sale`, its own rule, and an accreditation
    date) and nobody gave back."""
    O, P = MlOrdersOps, MlPaymentOps

    def paid(*statuses: str) -> Any:
        return select(P.payment_id).where(P.order_id == O.order_id, P.status.in_(statuses)).correlate(O).exists()

    rows = db.scalars(
        select(O.order_id).where(
            O.order_id.in_({int(o) for o in orders}),
            _is_a_sale(),
            # Given back with Mercado Libre's own money, it is a sale like any other.
            or_(paid("approved", "in_mediation"), and_(O.covered_by_marketplace.is_(True), paid("refunded"))),
        )
    )
    return {str(o) for o in rows}


def credited_for_good(documents: Iterable[Any]) -> set[int]:
    """Of the por fuera invoices and notes of one customer and total, the invoices (`ct_transaction`) that end credited
    with nothing that replaces them. In the order they were issued, each note closes the last invoice still open, and
    each new invoice, up to `MAX_DAYS` after the last note, replaces the one that note closed: a document is used once.
    The repetition of a Mercado Libre sale (`ml_reinvoice`) replaces none."""
    still_open: list[int] = []
    closed: dict[int, date] = {}  # in the order they were closed
    for doc in sorted(documents, key=lambda d: d.ct_transaction):
        if doc.tipo == "Nc":
            if still_open:
                closed[still_open.pop()] = doc.fecha
            continue
        last = next(reversed(closed), None)
        if last is not None and doc.ml_reinvoice is None and doc.fecha <= closed[last] + MAX_DAYS:
            del closed[last]
            still_open.append(last)
        else:
            still_open.append(doc.ct_transaction)
    return set(closed)


def _credited_again(db: Session, invoices: list[VentaFueraOperacion]) -> set[int]:
    """The ids of the invoices whose own note in por fuera cancels them out there (`credited_for_good`)."""
    OP = VentaFueraOperacion
    of_customer: dict[str, list[Any]] = defaultdict(list)
    for row in db.execute(
        select(OP.cliente_codigo, OP.ct_transaction, OP.tipo, OP.importe, OP.fecha, OP.ml_reinvoice).where(
            OP.cliente_codigo.in_({op.cliente_codigo for op in invoices}),
            OP.origen == ORIGEN_GBP,
            OP.tipo.in_(("Fc", "Nc")),
            OP.ct_transaction.is_not(None),
        )
    ):
        of_customer[row.cliente_codigo].append(row)
    return {
        op.id
        for op in invoices
        if op.ct_transaction
        in credited_for_good(
            r for r in of_customer[op.cliente_codigo] if abs(abs(r.importe) - abs(op.importe)) <= SAME_TOTAL
        )
    }


def sync(db: Session, since: date, until: date) -> list[int]:
    """Finds the cases of the invoices dated `since`..`until` and refreshes which ones, of any date, Mercado Libre
    counts. The ids of the operations it changed. Not committed."""
    OP = VentaFueraOperacion
    db.flush()
    found = find(db, since, until)
    known = db.scalars(
        select(OP).where(
            or_(
                OP.ml_reinvoice.is_not(None),
                OP.counted_in_ml.is_(True),
                and_(OP.origen == ORIGEN_GBP, OP.ct_transaction.in_(list(found))),
            )
        )
    ).all()
    changed: set[int] = set()
    for op in known:
        if op.origen == ORIGEN_GBP and since <= op.fecha <= until:
            case = found.get(op.ct_transaction)
            stored = case.stored() if case else None
            if op.ml_reinvoice != stored:
                op.ml_reinvoice = stored
                changed.add(op.id)
    firm = {op.id: op.ml_reinvoice["orders"] for op in known if op.ml_reinvoice and not op.ml_reinvoice["doubt"]}
    counting = orders_that_count(db, {o for orders in firm.values() for o in orders}) if firm else set()
    db.flush()  # `_credited_again` reads the cases found above
    cancelled_out = _credited_again(db, [op for op in known if op.id in firm]) if firm else set()
    moved = []
    for op in known:
        counted = op.id in firm and not counting.isdisjoint(firm[op.id]) and op.id not in cancelled_out
        if op.counted_in_ml != counted:
            op.counted_in_ml = counted
            moved.append(op.id)
            logger.info("ventas_fuera.ml_reinvoices: operation %s counted in Mercado Libre: %s", op.id, counted)
    db.flush()
    enqueue_fuera_operations(db, moved)
    return sorted(changed | set(moved))
