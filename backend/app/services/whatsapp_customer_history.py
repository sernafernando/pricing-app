"""The whole history of a chat's customer (owner 03/12: "con todo el historial de operaciones del cliente"): what they
bought por fuera, on Mercado Libre and Tienda Nube, their orders not invoiced yet and their guarantees.

Who sees what: reading the chat adds no permission. Each source (`SOURCES`) is offered only to who may already open its
own screen, with that screen's limits (`access`): the seller scope of por fuera and of the sales loaded in
Pricing, the brands of a PM on Mercado Libre. A `tplink.solo` user gets neither por fuera nor Mercado Libre.

How each one joins the customer, and what is not certain (`doubt`: shown apart, never added):
- por fuera, orders, guarantees: by the customer number. A guarantee without one but with the same DNI is doubtful.
- Mercado Libre: by the sale's invoice (`tb_commercial_transactions.mlo_id`; the sales table's own `cust_id` is always
  empty), doubtful when the buyer's document is missing or another one. A sale without an invoice joins by exactly the
  same document, when only one customer has it: it says "Sin factura vinculada" and is added once paid (owner 30/12).
- Tienda Nube: `tn_orders.cliente_id`, which `tn_clientes_match` keeps with the reason: certain by document.

Nothing is counted twice: an order appears only while it is not invoiced and did not come from Mercado Libre or Tienda
Nube; a Mercado Libre or Tienda Nube sale whose invoice is among the por fuera documents this user sees is added there
only (`_Reading.in_fuera`); a cart is one purchase. The totals add what was sold (`sums`): not what is cancelled,
returned, not paid, an order or doubtful.

Credit notes (owner 30/12: "tiene que traer fc nc fc el historial"): every one of the customer is shown and lowers the
total. `whatsapp_customer_credits` tells which invoice each one credits; the note goes with that invoice's source, so
who does not see the sale does not see its note. A Mercado Libre or Tienda Nube sale with a note is shown by its
documents.

Our copy of Mercado Libre's sales has almost none before May 2025; GBP's invoices start on 01/01/2025. A sale missing
there is shown, and added, by its invoice (owner 30/12). A note lowers only what this history added: not a sale already
returned on its channel, nor an invoice we do not find, nor one older than the period shown. An invoice credited in full
is no purchase; the one that replaces it is. A sale of this very buyer that was first invoiced under another customer
number and credited there comes with its invoice and its note.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import cached_property
from typing import Any, Literal, Optional, get_args

from sqlalchemy import and_, exists, func, or_, select, true
from sqlalchemy.orm import Session, aliased, selectinload

from app.models.commercial_transaction import CommercialTransaction
from app.models.item_transaction import ItemTransaction
from app.models.mercadolibre_order_detail import MercadoLibreOrderDetail
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.mercadolibre_user_data import MercadoLibreUserData
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentOps
from app.models.producto import ProductoERP
from app.models.rma_caso import RmaCaso
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader, presente_en_gbp
from app.models.tb_customer import TBCustomer
from app.models.tb_rma_header import TbRMAHeader
from app.models.tn_order import TnOrder
from app.models.usuario import Usuario
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea
from app.models.venta_pedido import EMITIDO, FACTURA, FUERA, VentaDocumento, VentaPedido
from app.services import clientes_alta, pm_scope, sales_list
from app.services import whatsapp_customer_credits as credits
from app.services.cliente_contacto import COMP_ID
from app.services.ml_daily_metrics import acceso_canal, board
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.ml_orders_ingestion.operation_status import PAID_ORDER_STATUSES
from app.services.permisos_service import PermisosService
from app.services.sales_list import ARGENTINA
from app.services.tn_clientes_match import doc_key, taxnumber_forms
from app.services.tplink_solo import es_tplink_solo
from app.services.ventas_fuera_gbp.canales import DF_SERIES_ML
from app.services.ventas_fuera_gbp.vigencia import vigente
from app.services.ventas_fuera_pdf import tn_envio
from app.services.whatsapp_alta import same_person

Source = Literal["fuera", "ml", "tn", "orders", "guarantees"]
SOURCES: tuple[Source, ...] = get_args(Source)

PERMISSION_TN = "ventas_tn.ver_dashboard"
PERMISSION_GBP_ORDERS = "pedidos.ver_pendientes"
PERMISSION_PRICING_SALES = "ventas_fuera.enter_orders"
PERMISSION_GUARANTEES = "rma.ver"

# Consumidor final and its like, already left out of Métricas: their operations are of many different people.
GENERIC_CUSTOMERS = frozenset({11, 3900})
RECENT_DAYS = 365
HISTORY_START = date(2000, 1, 1)
PENDING_EXPORT = 80  # GBP's export of the pending orders, the one Pedidos pendientes lists
DISCOUNT_ITEMS = (2953, 2954)
MAX_PRICING_SALES = 10_000

Tone = Literal["ok", "aviso", "peligro", "neutro"]


@dataclass(frozen=True)
class Tag:
    text: str
    tone: Tone


@dataclass(frozen=True)
class Row:
    key: str
    day: Optional[date]
    title: str
    amount: Optional[Decimal] = None
    detail: tuple[str, ...] = ()
    tags: tuple[Tag, ...] = ()
    # Why it may not be this customer's: such a row goes apart and is never added.
    doubt: Optional[str] = None
    sums: bool = False
    # A credit note lowers the total and is no purchase.
    refund: bool = False
    # The rows of one purchase (a Mercado Libre cart) share it.
    purchase: Optional[str] = None
    void: bool = False
    # What it adds, when it is not its amount.
    adds: Optional[Decimal] = None
    # An invoice credited in full: no purchase.
    credited: bool = False
    # When it was bought, if `day` is its invoice's.
    bought: Optional[date] = None
    # A Mercado Libre order with no invoice of its own: its cart's covers it.
    loose: bool = False
    items: frozenset[int] = frozenset()  # its products, of a Mercado Libre sale
    # Of a credit note, the day of the row it lowers.
    lowers: Optional[date] = None
    # GBP's document number: the order of one day's.
    order: int = 0


@dataclass(frozen=True)
class Page:
    rows: list[Row]
    count: int
    total: Decimal
    purchases: int
    last_purchase: Optional[date]
    doubtful: int


@dataclass(frozen=True)
class Access:
    """What this user may read, resolved once per request."""

    sources: tuple[Source, ...]
    fuera_sellers: Optional[tuple[str, ...]] = None
    gbp_orders: bool = False
    pricing_sales: bool = False


def access(db: Session, user: Usuario) -> Access:
    permisos = PermisosService(db)

    def has(code: str) -> bool:
        return permisos.tiene_permiso(user, code)

    tp_only = es_tplink_solo(db, user)
    sources: list[Source] = []
    sellers = None
    if not tp_only and acceso_canal.cumple(permisos, user, acceso_canal.VER_FUERA):
        try:
            sellers = vis.alcance_vendedor(db, user, has)
            sources.append("fuera")
        except vis.SinVendedor:
            pass  # por fuera answers 403 to them too
    if not tp_only and acceso_canal.cumple(permisos, user, acceso_canal.VER_ML):
        sources.append("ml")
    if has(PERMISSION_TN):
        sources.append("tn")
    gbp_orders, pricing_sales = has(PERMISSION_GBP_ORDERS), has(PERMISSION_PRICING_SALES)
    if gbp_orders or pricing_sales:
        sources.append("orders")
    if has(PERMISSION_GUARANTEES):
        sources.append("guarantees")
    return Access(tuple(sources), sellers, gbp_orders, pricing_sales)


def read(
    db: Session, user: Usuario, allowed: Access, source: Source, cust_id: int, *, recent: bool, limit: int, offset: int
) -> Page:
    """A page of one source, newest first and the doubtful ones after all the certain ones, so many of them never keep
    a certain one off the page; with the figures of all of it. `recent`: only the last 12 months. The caller checked that
    `source` is one of `allowed` and that the customer is not generic."""
    rows = _READERS[source](_Reading(db, user, allowed, cust_id))
    if recent:
        since = board.today_business() - timedelta(days=RECENT_DAYS)
        rows = [r for r in rows if r.day and r.day >= since]
        # The purchase is out of the period: its note would lower what is not added here.
        old = {r.key for r in rows if r.refund and r.sums and r.lowers and r.lowers < since}
        rows = [replace(r, sums=False, tags=(*r.tags, _OLDER)) if r.key in old else r for r in rows]
    rows.sort(key=lambda r: (r.doubt is None, r.day or date.min, r.order, r.key), reverse=True)
    added = [r for r in rows if r.sums and not r.doubt]
    bought = [r for r in added if not r.refund and not r.credited]
    return Page(
        rows=rows[offset : offset + limit],
        count=len(rows),
        total=sum(((r.amount if r.adds is None else r.adds) or Decimal(0) for r in added), Decimal(0)),
        purchases=len({r.purchase or r.key for r in bought}),
        last_purchase=max((r.bought or r.day for r in bought if r.day), default=None),
        doubtful=sum(r.doubt is not None for r in rows),
    )


def _products(count: int) -> tuple[str, ...]:
    return (f"{count} producto{'' if count == 1 else 's'}",) if count else ()


def _day(moment: Optional[datetime]) -> Optional[date]:
    """The day in Argentina; a date without a zone is already local (GBP's)."""
    if moment is None:
        return None
    return (moment.astimezone(ARGENTINA) if moment.tzinfo else moment).date()


def _document(db: Session, cust_id: int) -> Optional[tuple[str, str]]:
    return doc_key(
        db.scalar(select(TBCustomer.cust_taxnumber).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id == cust_id))
    )


# --- Por fuera ---

_IN_FUERA = Tag("Ya suma en Por fuera", "neutro")  # a sale of another channel
_FUERA_TITLES = {"Fc": "Factura", "Nc": "Nota de crédito", "Nd": "Nota de débito"}


@dataclass
class _Reading:
    """One request: a customer's history as this user may see it, each part read once."""

    db: Session
    user: Usuario
    allowed: Access
    cust_id: int

    @cached_property
    def document(self) -> Optional[tuple[str, str]]:
        return _document(self.db, self.cust_id)

    @cached_property
    def brands(self) -> Optional[set[tuple[str, str]]]:
        """The brands and categories of a PM; None for who sees every one."""
        pairs = pm_scope.get_pares_marca_categoria_usuario(self.db, self.user)
        return None if pairs is None else {(str(m).upper(), str(c).upper()) for m, c in pairs}

    @cached_property
    def fuera(self) -> dict[int, Row]:
        """The documents of Métricas → Clientes, read by the same function: same rows, seller scope and amounts. Plus
        `_counted_in_ml`."""
        if "fuera" not in self.allowed.sources:
            return {}
        everything = board.BoardFilter(date_from=HISTORY_START, date_to=board.today_business(), canal="fuera")
        everything = replace(everything, alcance_vendedores=self.allowed.fuera_sellers)
        with board.Board(self.db, everything, scope_pairs=None) as b:
            documents = b.fuera_compras_cliente(f"c:{self.cust_id}")
        rows = {}
        for d in documents:
            kind, _, number = d.documento.partition(" ")
            rows[d.operacion_id] = Row(
                key=f"fuera:{d.operacion_id}",
                day=d.fecha,
                title=f"{_FUERA_TITLES.get(kind, kind)} {number}",
                amount=sum((line.importe_con_iva for line in d.lineas), Decimal(0)),
                detail=_products(len(d.lineas)),
                tags=(_REFUND,) if d.devolucion else (),
                sums=True,
                refund=d.devolucion,
            )
        return rows | self._counted_in_ml()

    def _counted_in_ml(self) -> dict[int, Row]:
        """The invoices Métricas leaves out because Mercado Libre counts their sale (`ml_reinvoices`). Here that sale and
        its credit note cancel out, so the new invoice is the purchase."""
        OP, LN = VentaFueraOperacion, VentaFueraOperacionLinea
        articles = select(func.count(LN.articulo.distinct())).where(LN.operacion_id == OP.id).scalar_subquery()
        query = select(OP, articles).where(
            OP.cliente_codigo == str(self.cust_id),
            OP.counted_in_ml.is_(True),
            OP.fecha.between(HISTORY_START, board.today_business()),
            vigente(OP.__table__.c.origen, OP.__table__.c.fecha),
        )
        if self.allowed.fuera_sellers is not None:
            query = query.where(OP.vendedor.in_(self.allowed.fuera_sellers))
        return {
            op.id: Row(
                key=f"fuera:{op.id}",
                day=op.fecha,
                title=f"{_FUERA_TITLES.get(op.tipo, op.tipo)} {op.letra} {op.punto_venta:04d}-{op.numero:08d}",
                amount=op.importe,
                detail=_products(count),
                sums=True,
            )
            for op, count in self.db.execute(query)
        }

    @cached_property
    def in_fuera(self) -> frozenset[str]:
        """The sales of other channels (`credits.sale_links`) whose invoice is among the por fuera documents this user
        sees of the customer. Each invoice reaches its sale by GBP's transaction (a PDF has none: by letter, point of
        sale, number and date). Who does not see the invoice still adds the sale in its own channel."""
        if "fuera" not in self.allowed.sources:
            return frozenset()
        invoices = self.db.scalars(
            select(VentaFueraOperacion).where(
                VentaFueraOperacion.cliente_codigo == str(self.cust_id),
                VentaFueraOperacion.tipo == "Fc",  # a credit note adds no sale
            )
        ).all()
        invoices = [i for i in invoices if i.id in self.fuera] if invoices else []
        known = [i.ct_transaction for i in invoices if i.ct_transaction is not None]
        transactions = self.db.scalars(
            select(CommercialTransaction).where(CommercialTransaction.ct_transaction.in_(known))
        ).all()
        by_number = [i for i in invoices if i.ct_transaction is None]
        transactions += tn_envio.transacciones_erp(self.db, by_number, self.cust_id).values()
        return frozenset().union(*credits.sale_links(self.db, transactions).values())

    # --- Credit notes ---

    @cached_property
    def documents(self) -> list[credits.Document]:
        """The customer's invoices and credit notes; empty when there is no note nor a sale to show by its invoice."""
        needed = bool(self.credited_elsewhere) or self._has_only_invoiced
        return credits.read(self.db, self.cust_id, self._returned, without_notes=needed)

    @property
    def _has_only_invoiced(self) -> bool:
        """The customer may have a Mercado Libre invoice whose sale is not in our copy."""
        if "ml" not in self.allowed.sources:
            return False
        T, H, I, O = CommercialTransaction, MercadoLibreOrderHeader, ItemTransaction, SaleOrderHeader
        in_copy = exists().where(H.mlo_id == T.mlo_id, H.comp_id == T.comp_id)
        by_line = exists().where(
            I.comp_id == T.comp_id, I.ct_transaction == T.ct_transaction, I.it_note2.like("%Orden#%")
        )
        by_order = exists().where(
            O.comp_id == T.comp_id,
            O.soh_id == T.ct_soh_id,
            O.bra_id == T.ct_soh_bra_id,
            O.soh_id > 0,
            or_(O.mlo_id > 0, func.coalesce(O.soh_mlid, "") != ""),
        )
        invoices = exists().where(
            T.comp_id == COMP_ID,
            T.cust_id == self.cust_id,
            T.sd_id == 1,
            T.borrado_en_gbp_at.is_(None),
            or_(
                and_(T.mlo_id > 0, ~in_copy),
                and_(func.coalesce(T.mlo_id, 0) <= 0, or_(T.df_id.in_(DF_SERIES_ML), by_line, by_order)),
            ),
        )
        return bool(self.db.scalar(select(invoices)))

    @cached_property
    def visible_items(self) -> set[int]:
        """The products of the documents that are of the PM's brands."""
        items = {i for d in [*self.documents, *self.credited_elsewhere] for x in (d, *d.notes) for i in x.items}
        P = ProductoERP
        products = self.db.execute(select(P.item_id, P.marca, P.categoria).where(P.item_id.in_(items)))
        return {i for i, brand, group in products if ((brand or "").upper(), (group or "").upper()) in self.brands}

    def sees_all_of(self, document: credits.Document) -> bool:
        """Every product of the document is of the PM's brands; one without products is not."""
        return bool(document.items) and document.items <= self.visible_items

    def _returned(self, sales: set[str]) -> set[str]:
        """Which of these sales were cancelled or returned in full on their channel."""
        H = MercadoLibreOrderHeader
        ids = {kind: {int(s[3:]) for s in sales if s.startswith(kind)} for kind in ("ml:", "tn:")}
        headers = self.db.execute(
            select(H.mlo_id, H.mlorder_id, H.mlo_status, H.mlo_iscancelled).where(
                H.comp_id == COMP_ID, H.mlo_id.in_(ids["ml:"])
            )
        ).all()
        missing = {s[3:] for s in sales if s.startswith("ml#") and s[3:].isdigit()}
        states = _ml_states(self.db, [*(h.mlorder_id for h in headers), *missing])
        found = {f"ml#{n}" for n in missing if (s := states.get(n)) and (s.returned or s.status == "cancelled")}
        for h in headers:
            state = states.get(str(h.mlorder_id), _MlState())
            if state.returned or _ml_cancelled(h, state):
                found.add(f"ml:{h.mlo_id}")
        orders = self.db.execute(
            select(TnOrder.tn_order_id, TnOrder.status, TnOrder.cancelled_at, TnOrder.payment_status).where(
                TnOrder.tn_order_id.in_(ids["tn:"])
            )
        )
        return found | {f"tn:{o.tn_order_id}" for o in orders if _tn_cancelled(o) or o.payment_status in _TN_VOID}

    @cached_property
    def bought_by_document(self) -> list[Any]:
        """The Mercado Libre sales whose buyer has exactly the customer's document; `invoiced`: to somebody."""
        if self.document is None or "ml" not in self.allowed.sources:
            return []
        H, U, T = MercadoLibreOrderHeader, MercadoLibreUserData, CommercialTransaction
        forms = _exact_forms(self.document)
        buyers = select(U.mluser_id).where(
            or_(
                U.billing_doc_number.in_(forms),
                and_(func.coalesce(U.billing_doc_number, "") == "", U.identification_number.in_(forms)),
            )
        )
        invoiced = exists().where(
            T.mlo_id == H.mlo_id, T.comp_id == H.comp_id, T.cust_id > 0, T.borrado_en_gbp_at.is_(None)
        )
        found = self.db.execute(_ml_headers().add_columns(invoiced.label("invoiced")).where(H.mluser_id.in_(buyers)))
        return [h for h in found if _buyer(h) == self.document]

    @cached_property
    def credited_elsewhere(self) -> list[credits.Document]:
        """The invoices, with their notes, of those sales that were issued under another customer number and credited
        there in full. One that is still in force is that customer's sale, not this one's."""
        T = CommercialTransaction
        ids = {h.mlo_id for h in self.bought_by_document if h.invoiced}
        others = self.db.scalars(
            select(T.cust_id)
            .distinct()
            .where(
                T.comp_id == COMP_ID,
                T.mlo_id.in_(ids),
                T.sd_id == 1,
                T.cust_id > 0,
                T.cust_id.not_in({self.cust_id, *GENERIC_CUSTOMERS}),
                T.borrado_en_gbp_at.is_(None),
            )
        ).all()
        theirs = [d for other in others for d in credits.read(self.db, other, self._returned) if d.kind == "Fc"]
        mine = {f"ml:{i}" for i in ids}
        theirs = [d for d in theirs if d.sales & mine]
        in_force = {sale for d in theirs if not d.credited for sale in d.sales}
        return [d for d in theirs if d.sales <= mine and not d.sales & in_force]

    def source_of(self, invoice: credits.Document) -> Optional[Source]:
        """Where this user sees that invoice: por fuera first, as `in_fuera`. None: nowhere."""
        if invoice.operations & self.fuera.keys():
            return "fuera"
        for source in ("ml", "tn"):
            if any(sale.startswith(source) for sale in invoice.sales):
                return source if source in self.allowed.sources else None
        if self._marked and _follows(invoice):
            return self.source_of(invoice.replaces)
        # Por fuera leaves it out (an excluded seller, or credited by a note of another series): only for who sees all.
        return "fuera" if not invoice.operations and self._sees_all_fuera else None

    @property
    def _sees_all_fuera(self) -> bool:
        return "fuera" in self.allowed.sources and self.allowed.fuera_sellers is None

    @cached_property
    def notes(self) -> dict[int, tuple[Optional[Source], credits.Document]]:
        """Every credit note by `id`, with the source it is shown in: its invoice's."""
        found = {}
        elsewhere = [n for d in self.credited_elsewhere for n in d.notes]
        for n in [*(d for d in self.documents if d.kind == "Nc"), *elsewhere]:
            if (invoice := n.invoice or n.likely) is not None:
                source = self.source_of(invoice)
                if source == "fuera" and n.operations and not n.operations & self.fuera.keys():
                    source = "fuera" if self._sees_all_fuera else None  # another seller's
            elif n.operations:
                source = "fuera" if n.operations & self.fuera.keys() else None
            elif n.sales:
                source = self.source_of(n)
            else:
                sources = {self.source_of(i) for i in n.earlier}
                source = sources.pop() if len(sources) == 1 else "fuera" if self._sees_all_fuera else None
            found[id(n)] = (source, n)
        return found

    def credits_in(self, source: Source) -> tuple[list[credits.Document], list[credits.Document]]:
        """The invoices with a note, and the notes without an invoice, shown in `source`."""
        notes = [n for where, n in self.notes.values() if where == source]
        invoices = {id(n.invoice): n.invoice for n in notes if n.invoice is not None}
        return list(invoices.values()), [n for n in notes if n.invoice is None]

    @cached_property
    def _marked(self) -> list[credits.Document]:
        """Every document, once the invoices that replace another one know it."""
        documents = [*self.documents, *self.credited_elsewhere]
        credits.mark_replacements(documents)
        return documents

    @cached_property
    def replacing(self) -> dict[int, credits.Document]:
        """The invoices, by `id`, that repeat one this user sees credited in full."""
        return {id(d): d for d in self._marked if d.replaces is not None and self.source_of(d.replaces) is not None}


def _follows(invoice: credits.Document) -> bool:
    """It replaces another invoice and no source has it: it goes with that one."""
    return invoice.replaces is not None and not invoice.operations and not invoice.sales


def _again(r: _Reading, invoices: Iterable[credits.Document]) -> list[credits.Document]:
    """The invoices that replace any of these and that no source has (por fuera excludes some sellers): they go with the
    one they replace, or the purchase would vanish from the history."""
    old = {id(d) for d in invoices}
    return [d for d in r.replacing.values() if id(d.replaces) in old and _follows(d)]


def _fuera(r: _Reading) -> list[Row]:
    rows = dict(r.fuera)
    # The note of a sale of another channel goes there.
    for source, note in r.notes.values():
        invoice = note.invoice or note.likely
        if source != "fuera" and invoice is not None and invoice.sales:
            for operation in note.operations & rows.keys():
                del rows[operation]
    invoices, alone = r.credits_in("fuera")
    added = []

    def shown(d: credits.Document, **changes: Any) -> bool:
        """Changes the rows por fuera already has of a document."""
        found = d.operations & rows.keys()
        for operation in found:
            row = rows[operation]
            extra = {k: getattr(row, k) + v for k, v in changes.items() if k in ("detail", "tags")}
            rows[operation] = replace(row, **{**changes, **extra, "order": d.ct or 0})
        return bool(found)

    def seen(d: Optional[credits.Document]) -> tuple[Optional[date], Decimal]:
        """The day and the amount por fuera adds of an invoice."""
        if d is not None and placed.get(id(d)):
            return d.day, d.total
        found = [r.fuera[operation] for operation in (d.operations & r.fuera.keys() if d else ())]
        return max((row.day for row in found), default=None), sum((row.amount for row in found), Decimal(0))

    placed: dict[int, bool] = {}  # by `id`, whether it adds only for the invoice it replaces

    def place(d: credits.Document, follows: bool = False) -> None:
        placed[id(d)] = follows
        counted = follows or shown(d, tags=(_credit_tag(d),), credited=d.credited)
        if follows:
            row = _invoice_row(d, sums=True)
            added.append(replace(row, detail=(_replaces(d),), tags=(*row.tags, _REINVOICED)))
        elif not counted:
            added.append(replace(_invoice_row(d, sums=False), void=True))
        here = [n for n in d.notes if r.notes[id(n)][0] == "fuera"]
        day, amount = seen(d)
        for n, part in _shares(here, amount, d.credited):
            changes = {"sums": counted, "void": not counted, "adds": -part, "lowers": day}
            if not shown(n, detail=(_credits(n),), **changes):
                added.append(replace(_note_row(n, sums=counted), **changes))
        if counted:
            for new in _again(r, [d]):
                place(new, follows=True)

    for d in sorted(invoices, key=_follows):  # first the replaced ones, which bring the others
        if id(d) not in placed:
            place(d)
    spent: dict[int, Decimal] = defaultdict(Decimal)
    for n in alone:
        day, amount = seen(n.likely)
        amount = _rest(n, amount, spent)
        changes = {"sums": amount > 0, "adds": -amount, "lowers": day}
        if not shown(
            n, detail=(_why_alone(n),), tags=() if amount else (_ALREADY if n.likely else _NOT_FOUND,), **changes
        ):
            added.append(replace(_note_row(n, sums=amount > 0), **changes))
    for d in r.replacing.values():
        shown(d, detail=(_replaces(d),), tags=(_REINVOICED,))
    return [*rows.values(), *added]


# --- Credit notes ---

_REFUND = Tag("Devolución", "neutro")
_REINVOICED = Tag("Misma venta, refacturada", "neutro")
_NOT_FOUND = Tag("No encontramos la factura", "aviso")
_OLDER = Tag("De una compra anterior", "neutro")
_ALREADY = Tag("Ya descontada", "neutro")
_INVOICED_DAYS = timedelta(days=20)  # how long after a Mercado Libre sale its invoice may come


def _credit_tag(invoice: credits.Document) -> Tag:
    if invoice.credited:
        return Tag("Anulada con nota de crédito", "peligro")
    return Tag("Con nota de crédito", "aviso")


def _credits(note: credits.Document) -> str:
    whole = abs(note.invoice.total - note.total) <= credits.CENTS
    return f"{'Anula' if whole else 'Descuenta de'} la Factura {note.invoice.number}"


def _replaces(invoice: credits.Document) -> str:
    return f"Reemplaza a la Factura {invoice.replaces.number}"


def _why_alone(note: credits.Document) -> str:
    return "Puede ser de más de una factura" if note.likely else "No resta"


def _rest(note: credits.Document, amount: Decimal, spent: dict[int, Decimal]) -> Decimal:
    """What a note without a certain invoice lowers of the `amount` its likely one added, after every other note."""
    if note.likely is None:
        return Decimal(0)
    key = id(note.likely)
    taken = sum((n.total for n in note.likely.notes), Decimal(0)) + spent[key]
    lower = max(Decimal(0), min(note.total, amount - taken))
    spent[key] += lower
    return lower


def _shares(notes: list[credits.Document], amount: Decimal, credited: bool) -> list[tuple[credits.Document, Decimal]]:
    """What each note of an invoice lowers: together never more than the amount the invoice added, and all of it when
    they credit it in full."""
    shares = []
    for n in notes:
        part = amount if credited and n is notes[-1] else min(n.total, amount)
        shares.append((n, part))
        amount -= part
    return shares


def _invoice_row(d: credits.Document, *, sums: bool) -> Row:
    return Row(
        key=f"fc:{d.ct}",
        day=d.day,
        title=f"Factura {d.number}",
        amount=d.total,
        tags=(_credit_tag(d),) if d.notes else (),
        sums=sums,
        credited=d.credited,
        order=d.ct or 0,
    )


def _note_row(n: credits.Document, *, sums: bool) -> Row:
    return Row(
        key=f"nc:{n.ct}",
        day=n.day,
        title=f"Nota de crédito {n.number}",
        amount=-n.total,
        detail=(_why_alone(n) if n.invoice is None else _credits(n),),
        tags=(_REFUND,) if sums else (_REFUND, _ALREADY if n.invoice or n.likely else _NOT_FOUND),
        sums=sums,
        refund=True,
        order=n.ct or 0,
    )


def _with_credits(r: _Reading, source: Source, rows: list[Row]) -> list[Row]:
    """The sales of a channel with their credit notes. A sale with one is shown by its documents, each with its date,
    number and amount; a cart returned in part, or one a PM sees in part, keeps its rows and gets the notes under them."""
    credited, alone = r.credits_in(source)
    sold = {x.key: x for x in rows}
    rows = list(rows)
    added: dict[int, credits.Document] = {}
    if source == "ml":
        credited += [d for d in r.documents if d.kind == "Fc" and d.only_invoiced and r.source_of(d) == "ml"]
    for group in _by_sale(r, source, credited):
        keys = frozenset().union(*(d.sales for d in group))
        mine = [x for x in rows if x.key in keys]
        carts = {x.purchase for x in mine if x.purchase}
        mine += [x for x in rows if x.key not in keys and x.loose and x.purchase in carts]
        if not mine:
            mine = _unnamed(group, rows)
        limited = source == "ml" and r.brands is not None
        if limited and not mine:  # there is only the invoice: all of it is theirs, or they do not see it
            if not all(r.sees_all_of(d) for d in group):
                continue
            limited = False
        adding = [x for x in mine if x.sums and not x.doubt]
        whole = not limited and len(adding) in (0, len(mine))
        taken = {x.key for x in mine}
        rows = [x for x in rows if x.key not in taken]
        if not whole:
            rows += _partly(r, group, mine, adding, limited)
            continue
        shown = _documents(r, group, mine, bool(adding))
        rows += shown
        if shown[0].sums:
            added.update((id(d), d) for d in group)
    spent: dict[int, Decimal] = defaultdict(Decimal)
    for n in alone:
        if source != "ml" or r.brands is None or r.sees_all_of(n):
            found = [sold[k] for k in (n.likely.sales if n.likely else ()) if k in sold]
            found = [x for x in found if x.sums and not x.doubt]
            amount = sum((x.amount or Decimal(0) for x in found), Decimal(0))
            day = max((x.day for x in found if x.day), default=None)
            if invoice := added.get(id(n.likely)):  # shown by its documents
                day, amount = invoice.day, invoice.total
            amount = _rest(n, amount, spent)
            note = _note_row(n, sums=amount > 0)
            rows.append(replace(note, adds=-amount, lowers=day))
    return rows


def _unnamed(group: list[credits.Document], rows: list[Row]) -> list[Row]:
    """The Mercado Libre sale in our copy, without an invoice of its own, that these invoices are of although they do not
    name it: they name its cart, or are for its total a few days after it, or cover a cart we have only in part. Also a
    cancelled or returned one, or it would come back by its invoice; one in force goes first."""
    carts: dict[str, list[Row]] = defaultdict(list)
    for x in rows:
        if x.loose and (x.sums or x.void) and not x.doubt and x.purchase and x.day:
            carts[x.purchase].append(x)
    named = {f"pack:{s[3:]}" for d in group for s in d.sales if s.startswith("ml#")}
    best = None
    for d in group:
        for purchase, cart in carts.items():
            in_force = [x for x in cart if x.sums]
            of_all, of_these = (sum((x.amount or Decimal(0) for x in some), Decimal(0)) for some in (cart, in_force))
            covers_all = abs(of_all - d.total) <= credits.CENTS
            exact = covers_all or abs(of_these - d.total) <= credits.CENTS
            late = d.day - max(x.day for x in cart)
            if purchase in named:
                rank = 0
            elif not d.only_invoiced or not timedelta(0) <= late <= _INVOICED_DAYS:
                continue
            elif exact:
                rank = 1 if in_force else 3
            elif (
                in_force
                and purchase.startswith("pack:")
                and of_these < d.total
                and all(x.items and x.items <= d.items for x in in_force)
            ):
                rank = 2
            else:
                continue
            if best is None or (rank, late, purchase) < best[0]:
                # A cancelled order that the invoice does not cover stays as it is.
                best = (rank, late, purchase), cart if covers_all or not in_force else in_force
    return best[1] if best else []


def _by_sale(r: _Reading, source: Source, credited: list[credits.Document]) -> list[list[credits.Document]]:
    """The credited invoices with every other one of the same sale: the one that replaced it, if it is here too."""
    of_sale: dict[str, list[credits.Document]] = defaultdict(list)
    for d in [*r.documents, *r.credited_elsewhere]:
        if d.kind == "Fc" and d.sales and r.source_of(d) == source:
            for sale in d.sales:
                of_sale[sale].append(d)
    groups, seen = [], set()
    for first in credited:
        if id(first) in seen:
            continue
        seen.add(id(first))
        group = [first]
        for d in group:  # it grows while there are more
            before = [d.replaces] if id(d) in r.replacing and _follows(d) else []
            for other in (*(o for sale in d.sales for o in of_sale[sale]), *_again(r, [d]), *before):
                if id(other) not in seen:
                    seen.add(id(other))
                    group.append(other)
        groups.append(group)
    return groups


def _documents(r: _Reading, group: list[credits.Document], mine: list[Row], sums: bool) -> list[Row]:
    if not mine:  # our copy does not have the sale: it adds by its invoice, unless we know it was returned
        sums = any(d.adds for d in group)
        mine = [Row(key="", day=None, title="Solo tenemos la factura", void=not sums)]
    first = mine[0]
    doubt = next((x.doubt for x in mine if x.doubt), None)
    names = tuple(dict.fromkeys(t for x in mine for t in (*x.detail, x.title)))
    common = {
        "doubt": doubt,
        "purchase": first.purchase or f"invoice:{group[0].ct}",
        "void": first.void,
        "bought": min((x.day for x in mine if x.day), default=None),
    }
    state = [t for x in mine for t in x.tags if t != _NOT_INVOICED]
    rows = []
    for d in group:
        row = _invoice_row(d, sums=sums)
        again = (_REINVOICED,) if id(d) in r.replacing else ()
        replaces = (_replaces(d),) if again else ()
        tags = tuple(dict.fromkeys((*state, *row.tags, *again)))
        rows.append(replace(row, detail=names + replaces, tags=tags, **common))
        for n, part in _shares(d.notes, d.total, d.credited):
            note = replace(_note_row(n, sums=sums), doubt=doubt, void=first.void, adds=-part, lowers=d.day)
            rows.append(replace(note, tags=(_REFUND,)) if doubt else note)
    return rows


def _partly(r: _Reading, group: list[credits.Document], mine: list[Row], adding: list[Row], limited: bool) -> list[Row]:
    """The notes lower what the rows add, less what the channel already took off; never below zero."""
    zero = Decimal(0)
    notes = [n for d in group for n in d.notes]
    billed = max(d.total for d in group)
    # What the notes took off for good: an invoice issued again gives it back.
    off = sum((n.total for n in notes), zero) - (sum((d.total for d in group), zero) - billed)
    full = off >= billed - credits.CENTS
    seen = sum((x.amount or zero for x in mine), zero)
    adds = sum((x.amount or zero for x in adding), zero)
    own = [n for n in notes if limited and r.sees_all_of(n)]
    of_own = sum((n.total for n in own), zero)
    if limited:
        # A PM never reads the amount of other brands: of a note that mixes them, only what is left of their part, and
        # only when the sale is credited in full.
        mixed = [n for n in notes if n not in own and (not n.items or n.items & r.visible_items)]
        notes = own + (mixed[:1] if full and of_own < seen else [])
        off = min(off, of_own)
    lower = adds if full else min(adds, max(zero, off - (seen - adds)))
    day = max((x.day for x in adding if x.day), default=None)
    rows = [replace(x, credited=full, tags=(*x.tags, _credit_tag(group[0]))) for x in mine]
    for n in notes:
        amount = n.total if not limited or n in own else seen - of_own
        part = lower if n is notes[-1] else min(lower, amount)
        rows.append(replace(_note_row(n, sums=part > 0), amount=-amount, adds=-part, lowers=day))
        lower -= part
    return rows


# --- Mercado Libre ---

_CANCELLED = Tag("Cancelada", "peligro")
_NOT_INVOICED = Tag("Sin factura vinculada", "aviso")
_RETURNED = Tag("Devuelta", "peligro")
_NOT_PAID = Tag("Sin pago confirmado", "aviso")
_COLLECTED = {"approved", "in_mediation"}
_GIVEN_BACK = {"refunded", "charged_back"}
_ML_SHIPPING = {"delivered": Tag("Entregada", "ok"), "shipped": Tag("En camino", "neutro")}


@dataclass
class _MlSale:
    header: Any
    buyer: Optional[tuple[str, str]]
    invoiced: bool
    lines: list[Any] = field(default_factory=list)


@dataclass(frozen=True)
class _MlState:
    """What Mercado Libre last told of a sale."""

    status: Optional[str] = None
    shipping: Optional[str] = None
    pack: Optional[str] = None
    returned: bool = False


def _ml(r: _Reading) -> list[Row]:
    db, customer, visible = r.db, r.document, r.brands
    sales = _ml_sales(r)
    if not sales:
        return _with_credits(r, "ml", [])
    detail = (
        select(MercadoLibreOrderDetail, ProductoERP.descripcion, ProductoERP.marca, ProductoERP.categoria)
        .outerjoin(ProductoERP, ProductoERP.item_id == MercadoLibreOrderDetail.item_id)
        .where(MercadoLibreOrderDetail.mlo_id.in_(sales), MercadoLibreOrderDetail.comp_id == COMP_ID)
        .order_by(MercadoLibreOrderDetail.mlod_id)
    )
    for line, name, brand, category in db.execute(detail):
        if visible is None or ((brand or "").upper(), (category or "").upper()) in visible:
            sales[line.mlo_id].lines.append((line, line.mlo_title or name))
    states = _ml_states(db, [s.header.mlorder_id for s in sales.values()])
    found = []
    for s in sales.values():
        state = states.get(str(s.header.mlorder_id), _MlState())
        pack = state.pack or s.header.ml_pack_id
        found.append((s, state, f"pack:{pack}" if pack else f"ml:{s.header.mlo_id}"))
    # An invoice may cover the whole cart and name only one of its orders: the others without their own go with it.
    there = {s.header.mlo_id for s, _, _ in found if f"ml:{s.header.mlo_id}" in r.in_fuera}
    covered = {purchase for s, _, purchase in found if s.header.mlo_id in there}
    # A PM sees a sale by the lines of their brands: without one, not at all.
    rows = [
        _ml_row(
            s,
            customer,
            state,
            purchase,
            s.header.mlo_id in there or (purchase in covered and not s.invoiced),
        )
        for s, state, purchase in found
        if s.lines or visible is None
    ]
    return _with_credits(r, "ml", rows)


def _ml_headers() -> Any:
    H, U = MercadoLibreOrderHeader, MercadoLibreUserData
    return (
        select(
            H.mlo_id,
            H.mlorder_id,
            func.coalesce(H.ml_date_created, H.mlo_cd).label("moment"),
            H.mlo_status,
            H.mlo_iscancelled,
            H.ml_pack_id,
            H.mlo_transaction_amount,
            U.billing_doc_number,
            U.identification_number,
        )
        .outerjoin(U, U.mluser_id == H.mluser_id)
        .where(H.comp_id == COMP_ID)
    )


def _buyer(header: Any) -> Optional[tuple[str, str]]:
    return doc_key(header.billing_doc_number or header.identification_number)


def _ml_sales(r: _Reading) -> dict[int, _MlSale]:
    H, T = MercadoLibreOrderHeader, CommercialTransaction
    of_customer = select(T.mlo_id).where(
        T.comp_id == COMP_ID, T.cust_id == r.cust_id, T.mlo_id.is_not(None), T.borrado_en_gbp_at.is_(None)
    )
    own = r.db.execute(_ml_headers().where(H.mlo_id.in_(of_customer)))
    sales = {h.mlo_id: _MlSale(h, _buyer(h), True) for h in own}
    credited = {sale for d in r.credited_elsewhere for sale in d.sales}
    pending = [h for h in r.bought_by_document if not h.invoiced]
    # The other sales of whoever has exactly the customer's document, unless invoiced to somebody.
    if pending and _only_customer_with(r.db, r.document):
        for h in pending:
            sales.setdefault(h.mlo_id, _MlSale(h, _buyer(h), False))
    for h in r.bought_by_document:
        if f"ml:{h.mlo_id}" in credited:
            sales.setdefault(h.mlo_id, _MlSale(h, _buyer(h), True))
    return sales


def _exact_forms(document: tuple[str, str]) -> set[str]:
    """How that very document may be stored: `taxnumber_forms` also holds a CUIT's DNI and the other way round."""
    return {f for f in taxnumber_forms(document) if doc_key(f) == document}


def _only_customer_with(db: Session, document: tuple[str, str]) -> bool:
    same = select(func.count()).where(
        TBCustomer.comp_id == COMP_ID, TBCustomer.cust_taxnumber.in_(_exact_forms(document))
    )
    return db.scalar(same) == 1


def _ml_states(db: Session, order_ids: Iterable[Any]) -> dict[str, _MlState]:
    ids = {int(o) for o in order_ids if str(o or "").isdigit()}
    payments: dict[int, set[str]] = defaultdict(set)
    for order_id, status in db.execute(
        select(MlPaymentOps.order_id, MlPaymentOps.status).where(MlPaymentOps.order_id.in_(ids))
    ):
        payments[order_id].add(status)
    query = (
        select(
            MlOrdersOps.order_id,
            MlOrdersOps.status,
            MlOrdersOps.pack_id,
            MlOrdersOps.payment_status,
            MlShipmentOps.status.label("shipping"),
        )
        .outerjoin(MlShipmentOps, MlShipmentOps.shipment_id == MlOrdersOps.shipping_id)
        .where(MlOrdersOps.order_id.in_(ids))
    )
    states = {}
    for r in db.execute(query):
        # `payment_status` is only the first payment's: another one may have been collected.
        paid = payments.get(r.order_id) or {r.payment_status}
        returned = bool(paid & _GIVEN_BACK) and not paid & _COLLECTED
        states[str(r.order_id)] = _MlState(r.status, r.shipping, str(r.pack_id) if r.pack_id else None, returned)
    return states


def _ml_cancelled(header: Any, state: _MlState) -> bool:
    return bool(header.mlo_iscancelled) or "cancelled" in (header.mlo_status, state.status)


def _ml_row(sale: _MlSale, customer: Optional[tuple[str, str]], state: _MlState, purchase: str, in_fuera: bool) -> Row:
    h = sale.header
    cancelled = _ml_cancelled(h, state)
    void = cancelled or state.returned
    # Mercado Libre's own word when we have it; an invoiced sale was sold.
    paid = sale.invoiced or (state.status or h.mlo_status) in PAID_ORDER_STATUSES | {"partially_refunded"}
    amount = h.mlo_transaction_amount
    title = "Venta de Mercado Libre"
    if sale.lines:
        amount = sum(((x.mlo_unit_price or 0) * (x.mlo_quantity or 0) for x, _ in sale.lines), Decimal(0))
        first, name = sale.lines[0]
        units = int(first.mlo_quantity or 0)
        title = (name or title) + (f", {units} unidades" if units > 1 else "")
        others = len(sale.lines) - 1
        title += f" y {others} producto{'s' if others > 1 else ''} más" if others else ""
    doubt = None
    detail = [f"Venta {h.mlorder_id or h.mlo_id}"]
    if not sale.invoiced:
        detail.append(f"Unida por el mismo {sale.buyer[0].upper()}")
    elif sale.buyer is None or customer is None:
        whose = "del comprador" if sale.buyer is None else "del cliente"
        doubt = f"La factura es de este cliente, pero falta el documento {whose} para confirmarlo"
    elif not same_person(sale.buyer, customer):
        doubt = "La factura es de este cliente, pero el comprador tiene otro documento"
    if void:
        tags = [_CANCELLED if cancelled else _RETURNED]
    else:
        tags = [_ML_SHIPPING[state.shipping]] if state.shipping in _ML_SHIPPING else []
        if in_fuera:
            tags.append(_IN_FUERA)
        elif not sale.invoiced:
            tags.append(_NOT_INVOICED)
        if not paid:
            tags.append(_NOT_PAID)
    return Row(
        key=f"ml:{h.mlo_id}",
        day=_day(h.moment),
        title=title,
        amount=amount,
        detail=tuple(detail),
        tags=tuple(tags),
        doubt=doubt,
        sums=paid and not void and not in_fuera,
        purchase=purchase,
        void=void,
        loose=not sale.invoiced,
        items=frozenset(x.item_id for x, _ in sale.lines if x.item_id is not None),
    )


# --- Tienda Nube ---

_TN_CERTAIN = ("doc", "doc_cuit_dni")
_TN_DOUBTS = {"email": "Coincide solo el email", "phone": "Coincide solo el teléfono"}
_TN_VOID = {"refunded": Tag("Devuelto", "peligro"), "voided": Tag("Anulado", "peligro")}
# Part of the money came in or went back: how much is not kept apart, so they are not added either.
_TN_PAYMENT = _TN_VOID | {
    "partially_paid": Tag("Pagado en parte", "aviso"),
    "partially_refunded": Tag("Devuelto en parte", "aviso"),
}
_TN_SHIPPING = {"shipped": Tag("Enviado", "ok"), "delivered": Tag("Entregado", "ok")}


def _tn_cancelled(order: Any) -> bool:
    return order.cancelled_at is not None or order.status == "cancelled"


def _tn(r: _Reading) -> list[Row]:
    query = select(
        TnOrder.tn_order_id,
        TnOrder.number,
        TnOrder.status,
        TnOrder.payment_status,
        TnOrder.shipping_status,
        TnOrder.tn_created_at,
        TnOrder.cancelled_at,
        TnOrder.total,
        TnOrder.cliente_match_source,
    ).where(TnOrder.cliente_id == r.cust_id)
    orders = r.db.execute(query).all()
    rows = []
    for o in orders:
        cancelled = _tn_cancelled(o)
        paid = o.payment_status == "paid"
        if cancelled:
            tag = Tag("Cancelado", "peligro")
        elif not paid:
            tag = _TN_PAYMENT.get(o.payment_status, Tag("Sin pagar", "aviso"))
        else:
            tag = _TN_SHIPPING.get(o.shipping_status, Tag("Pagado", "neutro"))
        void = cancelled or o.payment_status in _TN_VOID
        there = not void and f"tn:{o.tn_order_id}" in r.in_fuera
        certain = o.cliente_match_source in _TN_CERTAIN
        rows.append(
            Row(
                key=f"tn:{o.tn_order_id}",
                day=_day(o.tn_created_at),
                title=f"Pedido {o.number or o.tn_order_id}",
                amount=o.total,
                tags=(tag, _IN_FUERA) if there else (tag,),
                doubt=None
                if certain
                else _TN_DOUBTS.get(o.cliente_match_source, "No quedó guardado qué dato coincide"),
                sums=paid and not void and not there,
                void=void,
            )
        )
    return _with_credits(r, "tn", rows)


# --- Orders: GBP's pending ones and the sales loaded in Pricing, while they are not invoiced ---

_NOT_YET = Tag("Sin facturar", "aviso")
_SALE_TAGS = {"draft": Tag("Borrador", "neutro"), "cancelled": Tag("Anulada", "peligro")}


def _orders(r: _Reading) -> list[Row]:
    db, user, allowed, cust_id = r.db, r.user, r.allowed, r.cust_id
    own = clientes_alta.vendedor_forzado(db, user)
    rows = _pricing_sales(db, user, cust_id) if allowed.pricing_sales else []
    if allowed.gbp_orders:
        rows += _gbp_orders(db, cust_id, allowed.pricing_sales, own)
    return rows


def _pricing_sales(db: Session, user: Usuario, cust_id: int) -> list[Row]:
    """An invoiced or credited one is already among the por fuera documents."""
    filters = sales_list.Filters(customer_id=cust_id, limit=MAX_PRICING_SALES)
    return [
        Row(
            key=f"sale:{s.id}",
            day=_day(s.creado_el),
            title=f"Venta de Pricing N° {s.id}",
            amount=s.total,
            detail=_products(len(s.lineas)),
            tags=(_SALE_TAGS.get(s.state, _NOT_YET),),
            void=s.state == "cancelled",
        )
        for s in sales_list.read(db, user, filters).pedidos
        if s.state not in ("invoiced", "credited")
    ]


def _gbp_orders(db: Session, cust_id: int, sees_sales: bool, own_seller: Optional[int]) -> list[Row]:
    H, T, D = SaleOrderHeader, CommercialTransaction, SaleOrderDetail
    invoiced = exists().where(T.ct_soh_id == H.soh_id, T.comp_id == H.comp_id, T.borrado_en_gbp_at.is_(None))
    invoiced = invoiced.where(or_(T.ct_soh_bra_id.is_(None), T.ct_soh_bra_id == H.bra_id))
    # The order GBP keeps for a sale loaded in Pricing: that sale is shown instead, or its invoice.
    sale = aliased(VentaPedido)
    shown = (
        exists()
        .where(VentaDocumento.pedido_id == sale.id)
        .where(VentaDocumento.clase == FACTURA, VentaDocumento.estado == EMITIDO)
    )
    if sees_sales:
        shown = or_(shown, and_(sale.canal == FUERA, true() if own_seller is None else sale.sm_id == own_seller))
    lines = (
        select(func.count())
        .where(
            D.comp_id == H.comp_id,
            D.bra_id == H.bra_id,
            D.soh_id == H.soh_id,
            D.sod_superseded_at.is_(None),
            func.coalesce(D.item_id, D.sod_item_id_origin).not_in(DISCOUNT_ITEMS),
        )
        .correlate(H)
        .scalar_subquery()
    )
    query = select(H.bra_id, H.soh_id, H.soh_cd, H.soh_total, lines.label("lines")).where(
        H.comp_id == COMP_ID,
        H.cust_id == cust_id,
        H.export_id == PENDING_EXPORT,
        H.export_activo.is_(True),
        presente_en_gbp(),
        H.mlo_id.is_(None),
        func.coalesce(H.soh_mlid, "") == "",
        func.coalesce(H.ws_internalid, "") == "",
        func.coalesce(H.tiendanube_number, "") == "",
        ~invoiced,
        ~exists().where(sale.gbp_bra_id == H.bra_id, sale.gbp_soh_id == H.soh_id, shown),
    )
    return [
        Row(
            key=f"order:{o.bra_id}-{o.soh_id}",
            day=_day(o.soh_cd),
            title=f"N° {o.soh_id}",
            amount=o.soh_total,
            detail=_products(o.lines),
            tags=(_NOT_YET,),
        )
        for o in db.execute(query)
    ]


# --- Guarantees: Pricing's cases and GBP's RMAs ---


def _guarantees(r: _Reading) -> list[Row]:
    db, cust_id, document = r.db, r.cust_id, r.document
    belongs = RmaCaso.cust_id == cust_id
    if document:
        same = and_(RmaCaso.cust_id.is_(None), RmaCaso.cliente_dni.in_(taxnumber_forms(document)))
        belongs = or_(belongs, same)
    rmas = db.execute(
        select(TbRMAHeader.bra_id, TbRMAHeader.rmah_id, TbRMAHeader.rmah_cd).where(
            TbRMAHeader.comp_id == COMP_ID, TbRMAHeader.cust_id == cust_id
        )
    ).all()
    of_customer = {r.rmah_id for r in rmas}
    cases = db.scalars(
        select(RmaCaso)
        .where(RmaCaso.activo.is_(True), belongs)
        .options(selectinload(RmaCaso.items), selectinload(RmaCaso.estado_caso))
    )
    rows, followed = [], set()
    for c in cases:
        doubt = None
        if c.cust_id is None:
            match = same_person(doc_key(c.cliente_dni), document)
            if not match:  # another taxpayer with the same DNI inside its CUIT
                continue
            if not of_customer.intersection(i.rmah_id for i in c.items):  # else GBP's RMA has the number
                doubt = f"Coincide el {match['dato']}, sin número de cliente"
        followed.update(i.rmah_id for i in c.items)
        product = next((i.producto_desc for i in c.items if i.producto_desc), None)
        state = c.estado_caso.valor if c.estado_caso else c.estado
        rows.append(
            Row(
                key=f"case:{c.id}",
                day=c.fecha_caso or _day(c.created_at),
                title=" · ".join(filter(None, (c.numero_caso, product))),
                tags=(Tag(state[:1].upper() + state[1:], "aviso"),) if state else (),
                doubt=doubt,
            )
        )
    # A GBP RMA that a case already follows is that case.
    rows += [
        Row(key=f"rma:{r.bra_id}-{r.rmah_id}", day=_day(r.rmah_cd), title=f"RMA de GBP N° {r.rmah_id}")
        for r in rmas
        if r.rmah_id not in followed
    ]
    return rows


_READERS: dict[Source, Callable[[_Reading], list[Row]]] = {
    "fuera": _fuera,
    "ml": _ml,
    "tn": _tn,
    "orders": _orders,
    "guarantees": _guarantees,
}
