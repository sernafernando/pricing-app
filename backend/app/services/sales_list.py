"""The list of the sales loaded in Pricing (odoo-roadmap G): from the draft on, newest first.

- Each sale is in exactly one state (owner, 28/12: one filter for each): annulled, or what its newest invoice says, or a
  draft while it has none. One whose invoice was refused or credited is in that state also while it is corrected.
- Who sees which is the rule of the whole screen: a user with a seller of their own who may not assign others, theirs.
- No cost and no markup comes out of here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Select, case, exists, func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.config import settings
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.odoo_cliente import OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.venta_pedido import (
    ANULADO,
    CERRADO,
    EMITIDO,
    FACTURA,
    FUERA,
    RECHAZADO,
    VentaDocumento,
    VentaPedido,
)
from app.schemas.ventas_fuera_pedidos import PedidoListadoOut, PedidosOut, SaleState, ShipmentSummaryOut
from app.services import cliente_contacto, clientes_alta, ventas_fuera_pedidos, ventas_pedidos
from app.services.clientes_busqueda import condicion_busqueda

ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
# A CUIT or DNI has at least these digits; fewer are the number of a sale or of an invoice.
_DOCUMENT_DIGITS = 7
_READY = "ready_to_ship"
_DELIVERED = "delivered"


@dataclass(frozen=True)
class Filters:
    q: str = ""
    state: Optional[SaleState] = None
    no_shipment: bool = False
    seller_id: Optional[int] = None
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    limit: int = 50
    offset: int = 0
    customer_id: Optional[int] = None


def read(db: Session, usuario: Usuario, filters: Filters) -> PedidosOut:
    """`counts` is of every state with the other filters; `total`, of the state asked for."""
    own = clientes_alta.vendedor_forzado(db, usuario)
    visible = [VentaPedido.canal == FUERA]
    if own is not None:
        visible.append(VentaPedido.sm_id == own)

    sales = _with_state().where(*visible, *_conditions(filters)).subquery()
    counts = dict(db.execute(select(sales.c.state, func.count()).group_by(sales.c.state)).tuples().all())
    page = select(sales.c.id, sales.c.state)
    if filters.state:
        page = page.where(sales.c.state == filters.state)
    states = dict(
        db.execute(page.order_by(sales.c.id.desc()).limit(filters.limit).offset(filters.offset)).tuples().all()
    )
    rows = db.scalars(
        select(VentaPedido)
        .where(VentaPedido.id.in_(states))
        .options(selectinload(VentaPedido.lineas))
        .order_by(VentaPedido.id.desc())
    ).all()
    shipments = _shipments(db, list(states))
    return PedidosOut(
        total=counts.get(filters.state, 0) if filters.state else sum(counts.values()),
        counts=counts,
        sellers=_sellers(db, visible) if own is None else [],
        with_shipments=settings.SALE_SHIPMENTS_ENABLED
        or bool(db.scalar(select(exists().where(EtiquetaEnvio.sale_order_id == VentaPedido.id, *visible)))),
        pedidos=[
            PedidoListadoOut(**sale.model_dump(), state=states[sale.id], shipment=shipments.get(sale.id))
            for sale in ventas_fuera_pedidos.salida(db, usuario, rows)
        ],
    )


def _with_state() -> Select:
    """The id and the state of each sale."""
    invoice = aliased(VentaDocumento)
    each = aliased(VentaDocumento)
    newest = (
        select(func.max(each.id))
        .where(each.pedido_id == VentaPedido.id, each.clase == FACTURA)
        .correlate(VentaPedido)
        .scalar_subquery()
    )
    # What is left is being sent.
    state = case(
        (VentaPedido.estado == ANULADO, "cancelled"),
        (invoice.id.is_(None), "draft"),
        ((invoice.estado == EMITIDO) & ventas_pedidos.is_credited(invoice), "credited"),
        (invoice.estado == EMITIDO, "invoiced"),
        (invoice.estado == RECHAZADO, "refused"),
        (invoice.estado == CERRADO, "closed"),
        (or_(invoice.intentos >= ventas_pedidos.INTENTOS_AVISO, invoice.proximo_intento_el.is_(None)), "review"),
        (invoice.intentos > 0, "unanswered"),
        else_="sending",
    )
    return select(VentaPedido.id, state.label("state")).outerjoin(invoice, invoice.id == newest)


def _conditions(filters: Filters) -> list[ColumnElement[bool]]:
    conditions = []
    if filters.q.strip():
        conditions.append(_matches(filters.q.strip()))
    if filters.seller_id is not None:
        conditions.append(VentaPedido.sm_id == filters.seller_id)
    if filters.customer_id is not None:
        conditions.append(VentaPedido.pricing_cust_id == filters.customer_id)
    if filters.date_from:
        conditions.append(VentaPedido.creado_el >= _start(filters.date_from))
    if filters.date_to:
        conditions.append(VentaPedido.creado_el < _start(filters.date_to + timedelta(days=1)))
    if filters.no_shipment:
        # An annulled one needs none.
        conditions += [
            VentaPedido.estado != ANULADO,
            ~exists().where(EtiquetaEnvio.sale_order_id == VentaPedido.id, EtiquetaEnvio.flag_envio.is_(None)),
        ]
    return conditions


def _start(day: date) -> datetime:
    return datetime.combine(day, time.min, ARGENTINA).astimezone(UTC)


def _matches(text: str) -> ColumnElement[bool]:
    """A short number is a sale's or an invoice's; the rest, a customer as in Clientes, or an invoice as it is printed."""

    def with_document(condition: ColumnElement[bool]) -> ColumnElement[bool]:
        return exists().where(VentaDocumento.pedido_id == VentaPedido.id, condition)

    found = []
    number = text.isascii() and text.isdigit()
    if number and len(text) <= 8:
        found.append(with_document(VentaDocumento.numero.endswith(f"-{int(text):08d}")))
    if number and int(text) < 2**31:
        found.append(VentaPedido.id == int(text))
    if number and len(text) < _DOCUMENT_DIGITS:
        return or_(*found)
    customer = VentaPedido.pricing_cust_id
    digits = "".join(c for c in text if c in "0123456789")
    if len(digits) >= _DOCUMENT_DIGITS and not any(c.isalpha() for c in text):
        found.append(customer.in_(select(OdooCliente.pricing_cust_id).where(OdooCliente.documento.contains(digits))))
    return or_(
        *found,
        customer.in_(
            select(OdooCliente.pricing_cust_id).where(OdooCliente.nombre.icontains(text, autoescape=True)),
        ),
        customer.in_(
            select(TBCustomer.cust_id).where(
                TBCustomer.comp_id == ventas_fuera_pedidos.COMP_ID, condicion_busqueda(text)
            )
        ),
        with_document(VentaDocumento.numero.contains(text, autoescape=True)),
    )


def _sellers(db: Session, visible: list[ColumnElement[bool]]) -> list[dict]:
    """The ones with sales, by name: also one that is not in use any more."""
    ids = db.scalars(select(VentaPedido.sm_id).where(*visible, VentaPedido.sm_id.is_not(None)).distinct()).all()
    names = cliente_contacto.nombres_vendedores(db, ids)
    sellers = [{"sm_id": i, "nombre": names.get(i) or f"Vendedor {i}"} for i in ids]
    return sorted(sellers, key=lambda s: (s["nombre"].casefold(), s["sm_id"]))


def _shipments(db: Session, sale_ids: list[int]) -> dict[int, ShipmentSummaryOut]:
    """Of the ones in circulation, the most behind and how many there are. With none, the last one that was taken out."""
    by_sale: dict[int, list] = {}
    for row in db.execute(
        select(EtiquetaEnvio.sale_order_id, EtiquetaEnvio.manual_status, EtiquetaEnvio.flag_envio)
        .where(EtiquetaEnvio.sale_order_id.in_(sale_ids))
        .order_by(EtiquetaEnvio.id)
    ):
        by_sale.setdefault(row.sale_order_id, []).append(row)
    summary = {}
    for sale_id, rows in by_sale.items():
        active = [r.manual_status or _READY for r in rows if r.flag_envio is None]
        if active:
            status = min(active, key=lambda s: (s != _READY, s == _DELIVERED))
            summary[sale_id] = ShipmentSummaryOut(status=status, count=len(active))
        else:
            last = rows[-1]
            summary[sale_id] = ShipmentSummaryOut(
                status=last.manual_status or _READY, flag=last.flag_envio, count=len(rows)
            )
    return summary
