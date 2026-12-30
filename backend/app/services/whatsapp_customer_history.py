"""The whole history of a chat's customer (owner 03/12: "con todo el historial de operaciones del cliente"): what they
bought por fuera, on Mercado Libre and Tienda Nube, their orders not invoiced yet and their guarantees.

Who sees what: reading the chat adds no permission. Each source (`SOURCES`) is offered only to who may already open its
own screen, with that screen's limits (`visible_sources`): the seller scope of por fuera and of the sales loaded in
Pricing, the brands of a PM on Mercado Libre. A `tplink.solo` user gets neither por fuera nor Mercado Libre.

How each one joins the customer, and what is not certain (`doubt`: shown apart, never added):
- por fuera, orders, guarantees: by the customer number. A guarantee without one but with the same DNI is doubtful.
- Mercado Libre: by the sale's invoice (`tb_commercial_transactions.mlo_id`; the sales table's own `cust_id` is always
  empty), doubtful when the buyer's document is missing or another one. A sale without an invoice joins by exactly the
  same document, when only one customer has it: it says "Sin factura vinculada" and is added once paid (owner 30/12).
- Tienda Nube: `tn_orders.cliente_id`, which `tn_clientes_match` keeps with the reason: certain by document.

Nothing is counted twice: an order appears only while it is not invoiced and did not come from Mercado Libre or Tienda
Nube; a Mercado Libre or Tienda Nube sale whose invoice is among the por fuera documents this user sees is added there
only (`_in_fuera`); a cart is one purchase. The totals add what was sold (`sums`): not what is cancelled, returned, not paid, an order or doubtful.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, Optional, get_args

from sqlalchemy import and_, exists, func, or_, select, true, tuple_
from sqlalchemy.orm import Session, aliased, selectinload

from app.models.commercial_transaction import CommercialTransaction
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
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.models.venta_pedido import EMITIDO, FACTURA, FUERA, VentaDocumento, VentaPedido
from app.services import clientes_alta, pm_scope, sales_list
from app.services.cliente_contacto import COMP_ID
from app.services.ml_daily_metrics import acceso_canal, board
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.ml_orders_ingestion.operation_status import PAID_ORDER_STATUSES
from app.services.permisos_service import PermisosService
from app.services.sales_list import ARGENTINA
from app.services.tn_clientes_match import doc_key, taxnumber_forms
from app.services.tplink_solo import es_tplink_solo
from app.services.ventas_fuera_gbp.canales import canales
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
    rows = _READERS[source](db, user, allowed, cust_id)
    if recent:
        since = board.today_business() - timedelta(days=RECENT_DAYS)
        rows = [r for r in rows if r.day and r.day >= since]
    rows.sort(key=lambda r: (r.doubt is None, r.day or date.min, r.key), reverse=True)
    added = [r for r in rows if r.sums and not r.doubt]
    bought = [r for r in added if not r.refund]
    return Page(
        rows=rows[offset : offset + limit],
        count=len(rows),
        total=sum((r.amount or Decimal(0) for r in added), Decimal(0)),
        purchases=len({r.purchase or r.key for r in bought}),
        last_purchase=max((r.day for r in bought if r.day), default=None),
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


def _fuera(db: Session, user: Usuario, allowed: Access, cust_id: int) -> list[Row]:
    """The documents of Métricas → Clientes, read by the same function: same rows, seller scope and amounts."""
    everything = board.BoardFilter(date_from=HISTORY_START, date_to=board.today_business(), canal="fuera")
    with board.Board(db, replace(everything, alcance_vendedores=allowed.fuera_sellers), scope_pairs=None) as b:
        documents = b.fuera_compras_cliente(f"c:{cust_id}")
    rows = []
    for d in documents:
        kind, _, number = d.documento.partition(" ")
        rows.append(
            Row(
                key=f"fuera:{d.operacion_id}",
                day=d.fecha,
                title=f"{_FUERA_TITLES.get(kind, kind)} {number}",
                amount=sum((line.importe_con_iva for line in d.lineas), Decimal(0)),
                detail=_products(len(d.lineas)),
                tags=(Tag("Devolución", "neutro"),) if d.devolucion else (),
                sums=True,
                refund=d.devolucion,
            )
        )
    return rows


@dataclass(frozen=True)
class _InFuera:
    """The sales of other channels whose invoice is among the por fuera documents this user sees of the customer."""

    ml_orders: frozenset[str] = frozenset()
    mlo_ids: frozenset[int] = frozenset()
    tn_orders: frozenset[int] = frozenset()

    def has_ml(self, header: Any) -> bool:
        return str(header.mlorder_id) in self.ml_orders or header.mlo_id in self.mlo_ids


def _in_fuera(db: Session, user: Usuario, allowed: Access, cust_id: int) -> _InFuera:
    """Por fuera also holds invoices of Mercado Libre and Tienda Nube sales. Each invoice reaches its sale by GBP's
    transaction (a PDF has none: by letter, point of sale, number and date) and that one's order. Only the documents
    that por fuera shows this user: who does not see the invoice still adds the sale in its own channel."""
    if "fuera" not in allowed.sources:
        return _InFuera()
    invoices = db.scalars(
        select(VentaFueraOperacion).where(
            VentaFueraOperacion.cliente_codigo == str(cust_id),
            VentaFueraOperacion.tipo == "Fc",  # a credit note adds no sale
        )
    ).all()
    if not invoices:
        return _InFuera()
    shown = {row.key for row in _fuera(db, user, allowed, cust_id)}
    invoices = [i for i in invoices if f"fuera:{i.id}" in shown]
    known = [i.ct_transaction for i in invoices if i.ct_transaction is not None]
    transactions = db.scalars(
        select(CommercialTransaction).where(CommercialTransaction.ct_transaction.in_(known))
    ).all()
    transactions += tn_envio.transacciones_erp(db, [i for i in invoices if i.ct_transaction is None], cust_id).values()
    orders = {(t.ct_soh_id, t.ct_soh_bra_id) for t in transactions if t.ct_soh_id is not None}
    headers = db.execute(
        select(SaleOrderHeader.mlo_id, SaleOrderHeader.ws_internalid).where(
            SaleOrderHeader.comp_id == COMP_ID, tuple_(SaleOrderHeader.soh_id, SaleOrderHeader.bra_id).in_(orders)
        )
    ).all()
    tn = {o.tn_order_id for o in tn_envio.ordenes_tn(db, transactions).values()}
    # GBP keeps the Tienda Nube order in its own order too.
    tn |= {int(h.ws_internalid) for h in headers if (h.ws_internalid or "").isdecimal()}
    documents = canales(db, (t.ct_transaction for t in transactions)).values()
    return _InFuera(
        frozenset(order for found in documents for order in found.ordenes),
        frozenset(h.mlo_id for h in headers if h.mlo_id is not None),
        frozenset(tn),
    )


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


def _ml(db: Session, user: Usuario, allowed: Access, cust_id: int) -> list[Row]:
    customer = _document(db, cust_id)
    sales = _ml_sales(db, cust_id, customer)
    if not sales:
        return []
    brands = pm_scope.get_pares_marca_categoria_usuario(db, user)
    visible = None if brands is None else {(str(m).upper(), str(c).upper()) for m, c in brands}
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
    in_fuera = _in_fuera(db, user, allowed, cust_id)
    found = []
    for s in sales.values():
        state = states.get(str(s.header.mlorder_id), _MlState())
        pack = state.pack or s.header.ml_pack_id
        found.append((s, state, f"pack:{pack}" if pack else f"ml:{s.header.mlo_id}"))
    # An invoice may cover the whole cart and name only one of its orders: the others without their own go with it.
    covered = {purchase for s, _, purchase in found if in_fuera.has_ml(s.header)}
    # A PM sees a sale by the lines of their brands: without one, not at all.
    return [
        _ml_row(
            s,
            customer,
            state,
            purchase,
            in_fuera.has_ml(s.header) or (purchase in covered and not s.invoiced),
        )
        for s, state, purchase in found
        if s.lines or visible is None
    ]


def _ml_sales(db: Session, cust_id: int, customer: Optional[tuple[str, str]]) -> dict[int, _MlSale]:
    H, U, T = MercadoLibreOrderHeader, MercadoLibreUserData, CommercialTransaction
    header = (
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

    def sale(r: Any, invoiced: bool) -> _MlSale:
        return _MlSale(r, doc_key(r.billing_doc_number or r.identification_number), invoiced)

    of_customer = select(T.mlo_id).where(
        T.comp_id == COMP_ID, T.cust_id == cust_id, T.mlo_id.is_not(None), T.borrado_en_gbp_at.is_(None)
    )
    sales = {r.mlo_id: sale(r, True) for r in db.execute(header.where(H.mlo_id.in_(of_customer)))}
    if customer is None or not _only_customer_with(db, customer):
        return sales
    # The other sales of whoever has exactly the customer's document, unless invoiced to somebody.
    forms = _exact_forms(customer)
    buyers = select(U.mluser_id).where(
        or_(
            U.billing_doc_number.in_(forms),
            and_(func.coalesce(U.billing_doc_number, "") == "", U.identification_number.in_(forms)),
        )
    )
    invoiced = exists().where(
        T.mlo_id == H.mlo_id, T.comp_id == H.comp_id, T.cust_id > 0, T.borrado_en_gbp_at.is_(None)
    )
    for r in db.execute(header.where(H.mluser_id.in_(buyers), ~invoiced)):
        found = sale(r, False)
        if found.buyer == customer:
            sales.setdefault(r.mlo_id, found)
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


def _ml_row(sale: _MlSale, customer: Optional[tuple[str, str]], state: _MlState, purchase: str, in_fuera: bool) -> Row:
    h = sale.header
    cancelled = bool(h.mlo_iscancelled) or "cancelled" in (h.mlo_status, state.status)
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


def _tn(db: Session, user: Usuario, allowed: Access, cust_id: int) -> list[Row]:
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
    ).where(TnOrder.cliente_id == cust_id)
    orders = db.execute(query).all()
    in_fuera = _in_fuera(db, user, allowed, cust_id).tn_orders if orders else frozenset()
    rows = []
    for o in orders:
        cancelled = o.cancelled_at is not None or o.status == "cancelled"
        paid = o.payment_status == "paid"
        if cancelled:
            tag = Tag("Cancelado", "peligro")
        elif not paid:
            tag = _TN_PAYMENT.get(o.payment_status, Tag("Sin pagar", "aviso"))
        else:
            tag = _TN_SHIPPING.get(o.shipping_status, Tag("Pagado", "neutro"))
        void = cancelled or o.payment_status in _TN_VOID
        there = o.tn_order_id in in_fuera and not void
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
    return rows


# --- Orders: GBP's pending ones and the sales loaded in Pricing, while they are not invoiced ---

_NOT_YET = Tag("Sin facturar", "aviso")
_SALE_TAGS = {"draft": Tag("Borrador", "neutro"), "cancelled": Tag("Anulada", "peligro")}


def _orders(db: Session, user: Usuario, allowed: Access, cust_id: int) -> list[Row]:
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


def _guarantees(db: Session, user: Usuario, allowed: Access, cust_id: int) -> list[Row]:
    document = _document(db, cust_id)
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


_READERS: dict[Source, Callable[[Session, Usuario, Access, int], list[Row]]] = {
    "fuera": _fuera,
    "ml": _ml,
    "tn": _tn,
    "orders": _orders,
    "guarantees": _guarantees,
}
