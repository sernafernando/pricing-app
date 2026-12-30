"""A customer's invoices and credit notes in GBP, and which invoice each note credits (owner 30/12: "tiene que traer fc
nc fc el historial"). Only facts: who may see each one, and what it adds, is `whatsapp_customer_history`'s.

GBP hardly ever keeps which invoice a note credits (39 of 488 by its line; never by the Mercado Libre sale). So, in order:
1. the original line, when it is there;
2. an invoice of that customer, not after the note, of the same total. Of several: the one with a product of the note,
   then one that adds nothing by itself (returned on its channel, or left out of por fuera), then the latest;
3. a partial note: the only earlier invoice with a product of it, or the only earlier invoice.
Otherwise it has no invoice, only a `likely` one when several fit: that is where its amount is held. All the notes of an
invoice never take more than its total."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.models.commercial_transaction import CommercialTransaction
from app.models.item_transaction import ItemTransaction
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.sale_order_header import SaleOrderHeader
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services.cliente_contacto import COMP_ID
from app.services.ventas_fuera_gbp.canales import DF_SERIES_ML, canales
from app.services.ventas_fuera_pdf import tn_envio

INVOICE, NOTE = "Fc", "Nc"
_KINDS = {1: INVOICE, 3: NOTE}  # `sd_id`; GBP's 6, 23 and 66 are receipts and opening balances, not notes
CENTS = Decimal(1)  # two totals this close are the same: the notes are rounded
_RETURN_DAYS = timedelta(days=90)
_REINVOICED_DAYS = timedelta(days=7)


@dataclass(eq=False)
class Document:
    kind: str
    number: str  # "A 0004-00018734"
    day: date
    total: Decimal  # with IVA, never negative
    ct: Optional[int] = None
    operations: set[int] = field(default_factory=set)  # of por fuera
    items: set[int] = field(default_factory=set)
    # Of another channel: "ml:<mlo_id>", "tn:<order>"; "ml#<order>" (or "ml#id..", "ml#ct..") a Mercado Libre one that
    # our copy of the sales does not have.
    sales: frozenset[str] = frozenset()
    adds: bool = True  # an invoice whose sale was not returned nor left out
    left: Decimal = Decimal(0)  # of an invoice, what no note credits
    held: Decimal = Decimal(0)  # of an invoice, what notes that may be of another one would take
    notes: list[Document] = field(default_factory=list)
    invoice: Optional[Document] = None  # of a note
    likely: Optional[Document] = None  # of a note that fits several invoices
    earlier: list[Document] = field(default_factory=list)  # of a note that fits none: the customer's until then
    replaces: Optional[Document] = None

    def __post_init__(self) -> None:
        self.left = self.total

    @property
    def only_invoiced(self) -> bool:
        """Of a Mercado Libre sale that our copy does not have: this invoice is all there is of it."""
        return any(s.startswith("ml#") for s in self.sales)

    @property
    def credited(self) -> bool:
        return self.left <= CENTS


def _real(number: Optional[int]) -> bool:
    """GBP writes -1 (or 0) where a document has no order or no sale."""
    return number is not None and number > 0


def sale_links(db: Session, transactions: Iterable[Any]) -> dict[int, frozenset[str]]:
    """The Mercado Libre and Tienda Nube sales of each GBP document, by the exact number it, its lines' note or its order
    keep of them."""
    found = {t.ct_transaction: t for t in transactions}
    if not found:
        return {}
    H, M = SaleOrderHeader, MercadoLibreOrderHeader
    orders = {(t.ct_soh_id, t.ct_soh_bra_id) for t in found.values() if _real(t.ct_soh_id)}
    headers = {
        (h.soh_id, h.bra_id): h
        for h in db.execute(
            select(H.soh_id, H.bra_id, H.mlo_id, H.ws_internalid).where(
                H.comp_id == COMP_ID, tuple_(H.soh_id, H.bra_id).in_(orders)
            )
        )
    }
    tn = tn_envio.ordenes_tn(db, (t for t in found.values() if _real(t.ct_soh_id)))
    named = canales(db, found)
    numbers = {number for c in named.values() for number in c.ordenes}
    ids = {t.mlo_id for t in found.values()} | {h.mlo_id for h in headers.values()}
    in_copy = set(db.scalars(select(M.mlo_id).where(M.comp_id == COMP_ID, M.mlo_id.in_(ids - {None}))))
    ml: dict[str, set[int]] = defaultdict(set)
    for mlo_id, number in db.execute(
        select(M.mlo_id, M.mlorder_id).where(M.comp_id == COMP_ID, M.mlorder_id.in_(numbers))
    ):
        ml[number].add(mlo_id)
    links = {}
    for ct, t in found.items():
        order = (t.ct_soh_id, t.ct_soh_bra_id)
        header = headers.get(order)
        sales = {f"ml:{mlo_id}" for number in named[ct].ordenes for mlo_id in ml[number]}
        own = {mlo_id for mlo_id in (t.mlo_id, header and header.mlo_id) if _real(mlo_id)}
        sales |= {f"ml:{mlo_id}" for mlo_id in own & in_copy}
        if not sales:
            sales = {f"ml#{number}" for number in named[ct].ordenes} or {f"ml#id{mlo_id}" for mlo_id in own}
        if order in tn:
            sales.add(f"tn:{tn[order].tn_order_id}")
        # GBP keeps the Tienda Nube order in its own order too.
        if header and (header.ws_internalid or "").isdecimal():
            sales.add(f"tn:{int(header.ws_internalid)}")
        if not sales and t.df_id in DF_SERIES_ML:
            sales.add(f"ml#ct{ct}")
        links[ct] = frozenset(sales)
    return links


def _number(letter: Optional[str], point: Optional[int], digits: int) -> str:
    return f"{(letter or '').strip()} {point or 0:04d}-{digits:08d}".strip()


def read(
    db: Session, cust_id: int, returned: Callable[[set[str]], set[str]], *, without_notes: bool = False
) -> list[Document]:
    """The customer's documents with each note tied to its invoice; empty when they have no note, unless
    `without_notes`. `returned`: which of these sales were cancelled or returned in full on their channel."""
    T, I, O = CommercialTransaction, ItemTransaction, VentaFueraOperacion
    in_gbp = db.execute(
        select(
            T.ct_transaction, T.sd_id, T.ct_kindOf, T.ct_pointOfSale, T.ct_docNumber, T.ct_date, T.ct_total, T.mlo_id,
            T.ct_soh_id, T.ct_soh_bra_id, T.df_id,
        ).where(
            T.comp_id == COMP_ID,
            T.cust_id == cust_id,
            T.sd_id.in_(_KINDS),
            T.borrado_en_gbp_at.is_(None),
            func.coalesce(T.ct_isCancelled, False).is_(False),
            T.ct_total.is_not(None),
            T.ct_date.is_not(None),
        )
    ).all()  # fmt: skip
    operations = db.execute(
        select(O.id, O.ct_transaction, O.tipo, O.letra, O.punto_venta, O.numero, O.fecha, O.importe).where(
            O.cliente_codigo == str(cust_id), O.tipo.in_((INVOICE, NOTE))
        )
    ).all()
    if not without_notes and not any(t.sd_id == 3 for t in in_gbp) and not any(o.tipo == NOTE for o in operations):
        return []

    documents, by_ct, by_number = [], {}, {}
    for t in in_gbp:
        digits = int(re.sub(r"\D", "", t.ct_docNumber or "") or 0)
        d = Document(
            kind=_KINDS[t.sd_id],
            number=_number(t.ct_kindOf, t.ct_pointOfSale, digits),
            day=t.ct_date.date(),
            total=abs(t.ct_total),
            ct=t.ct_transaction,
        )
        documents.append(d)
        by_ct[d.ct] = d
        if digits:
            by_number[d.kind, d.number] = d
    for o in operations:
        number = _number(o.letra, o.punto_venta, o.numero)
        d = by_ct.get(o.ct_transaction) or by_number.get((o.tipo, number))
        if d is None:
            d = Document(kind=o.tipo, number=number, day=o.fecha, total=abs(o.importe), ct=o.ct_transaction)
            documents.append(d)
            by_number[o.tipo, number] = d
        d.operations.add(o.id)

    originals: dict[int, set[int]] = defaultdict(set)
    lines = select(I.ct_transaction, I.item_id, I.it_transaction_original).where(
        I.comp_id == COMP_ID, I.ct_transaction.in_(by_ct)
    )
    for line in db.execute(lines):
        d = by_ct[line.ct_transaction]
        if line.item_id is not None:
            d.items.add(line.item_id)
        if d.kind == NOTE and line.it_transaction_original:
            originals[line.it_transaction_original].add(d.ct)
    credits = {
        note: by_ct[ct]
        for line, ct in db.execute(
            select(I.it_transaction, I.ct_transaction).where(I.comp_id == COMP_ID, I.it_transaction.in_(originals))
        )
        if ct in by_ct and by_ct[ct].kind == INVOICE
        for note in originals[line]
    }

    links = sale_links(db, in_gbp)
    void = returned({sale for sales in links.values() for sale in sales})
    invoices = [d for d in documents if d.kind == INVOICE]
    for d in documents:
        d.sales = links.get(d.ct, frozenset())
    for d in invoices:
        d.adds = bool(d.operations) or bool(d.sales - void)
    notes = sorted((d for d in documents if d.kind == NOTE), key=lambda d: (d.day, d.ct or 0))
    for note in notes:
        _tie(note, invoices, credits.get(note.ct))
    # Only then the doubtful ones, over what the certain ones left.
    for note in notes:
        if note.invoice is None:
            _hold(note, invoices)
    return documents


def _candidates(note: Document, invoices: list[Document]) -> list[Document]:
    return [
        i
        for i in invoices
        if i.day <= note.day
        and (i.ct is None or note.ct is None or i.ct < note.ct)
        and i.left - i.held >= note.total - CENTS
    ]


def _tie(note: Document, invoices: list[Document], original: Optional[Document]) -> None:
    before = _candidates(note, invoices)
    same = [i for i in before if abs(i.total - note.total) <= CENTS]
    alike = [i for i in before if i.items & note.items] or before
    if original is None and same:
        original = max(
            same,
            key=lambda i: (
                bool(i.items & note.items),
                not i.adds and note.day - i.day <= _RETURN_DAYS,
                i.day,
                i.ct or 0,
            ),
        )
    elif original is None and len(alike) == 1:
        original = alike[0]
    if original is not None:
        note.invoice = original
        original.notes.append(note)
        original.left = max(Decimal(0), original.left - note.total)


def _hold(note: Document, invoices: list[Document]) -> None:
    before = _candidates(note, invoices)
    if not before:
        note.earlier = [i for i in invoices if i.day <= note.day]
        return
    alike = [i for i in before if i.items & note.items] or before
    note.likely = max(alike, key=lambda i: (i.adds, i.day, i.ct or 0))
    note.likely.held += note.total


def mark_replacements(documents: list[Document]) -> None:
    """An invoice that repeats one credited in full (same total, issued after its note and up to a week later) is the same
    sale invoiced again. Only a mark, it changes no figure, and only when there is a single candidate each way."""
    claims: dict[int, list[Document]] = defaultdict(list)
    found: dict[int, Document] = {}
    for old in documents:
        if old.kind != INVOICE or not old.notes or not old.credited:
            continue
        note = max(old.notes, key=lambda n: (n.day, n.ct or 0))
        new = [
            d
            for d in documents
            if d.kind == INVOICE
            and d is not old
            and abs(d.total - old.total) <= CENTS
            and note.day <= d.day <= note.day + _REINVOICED_DAYS
            and (d.ct is None or note.ct is None or d.ct > note.ct)
            and (not d.sales or d.sales & old.sales)  # else it is of another sale
        ]
        new.sort(key=lambda d: (d.day, d.ct or 0))
        if len(new) > 1 and new[0].credited and new[0].notes:
            # Credited too before the next one came: that one replaces it, not `old`.
            last = max((n.day, n.ct or 0) for n in new[0].notes)
            if last < (new[1].day, new[1].ct or 0):
                new = new[:1]
        if len(new) == 1:
            found[id(new[0])] = new[0]
            claims[id(new[0])].append(old)
    for key, olds in claims.items():
        if len(olds) == 1:
            found[key].replaces = olds[0]
