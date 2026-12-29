"""The shipment of a venta por fuera, loaded and seen from the sale (odoo-roadmap F).

It is a manual shipment like any other (`etiquetas_envio`): Envíos lists it, scans it and pays it as always. What makes
it of a sale is `sale_order_id`, never its invoice: another invoice of the same sale leaves it as it is.

- It is loaded as soon as the sale is saved. A second one is loaded only by who was seeing the first.
- From here it is corrected only until it is scanned or sent. Afterwards, in Envíos.
- Annulling the sale cancels it, unless it is already on its way: somebody has to go and get it.
- Cancelled with its sale, the depot does not see it nor scan it (owner, 28/12); the sale still shows it.
- Its cost has the sources of ventas por fuera (`ventas_fuera_pdf/envios`), and it always counts in the sale's markup,
  once, whether the sale charges a shipping or we pay it (owner, 28/12). Ventas por fuera and Métricas count it only on
  the line that charges it.
- What the customer is charged for it goes in the sale by itself: `services/sale_shipping_charge`.
- With `SALE_SHIPMENTS_ENABLED` off nothing is loaded nor corrected; the ones there are still seen and cancelled.

Every step is in the history of the sale's chat, also what is done to it in Envíos.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.config import settings
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.odoo_cliente import OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.transporte import Transporte
from app.models.usuario import Usuario
from app.models.venta_pedido import (
    ANULADO,
    EMITIDO,
    FACTURA,
    VentaDocumento,
    VentaPedido,
)
from app.schemas.sale_shipments import (
    CarrierOut,
    ChargeOut,
    ChargeQuoteOut,
    NewShipmentIn,
    PrefillOut,
    ShipmentIn,
    ShipmentOut,
    ShipmentsOut,
    TransportOut,
)
from app.services import document_history, sale_shipping_charge, shipping_prices, ventas_fuera_pedidos, ventas_pedidos
from app.services import ventas_fuera_precios as precios
from app.services.document_history import SALES_ORDER, Change
from app.services.etiquetas import manual_shipment, zonas_apagadas
from app.services.etiquetas.logistica_historial_origen import marcar_origen_logistica
from app.services.permisos_service import PermisosService
from app.services.ventas_fuera_pdf.envios import FUENTE_DESCONOCIDO
from app.services.ventas_fuera_pdf.tn_envio import CostoEnvio, costos_de_envios
from app.services.ventas_fuera_pdf.ventas import ENVIOS
from app.services.ventas_fuera_pedidos import CambioAjeno, DatosInvalidos

PERMISO_CARGAR = "pedidos.crear_envio_flex"
PERMISO_VENTAS = "ventas_fuera.enter_orders"
PERMISO_COSTO = "envios_flex.config"
CANCELLED = "envio_cancelado"
READY = "ready_to_ship"
_FLAGS = {CANCELLED: "cancelado", "duplicado": "duplicado", "mal_pasado": "mal pasado", "otro": "fuera de circuito"}
_STREET_AND_NUMBER = re.compile(r"^(.+?)\s+(\d+)\s*$")
# What the window has, and how the history calls it.
_FIELDS = {
    "fecha_envio": ("fecha_envio", "Fecha de envío"),
    "receiver_name": ("manual_receiver_name", "Destinatario"),
    "phone": ("manual_phone", "Teléfono"),
    "street_name": ("manual_street_name", "Calle"),
    "street_number": ("manual_street_number", "Número"),
    "zip_code": ("manual_zip_code", "Código postal"),
    "city_name": ("manual_city_name", "Ciudad"),
    "logistica_id": ("logistica_id", "Logística"),
    "transporte_id": ("transporte_id", "Transporte"),
    "comment": ("manual_comment", "Observaciones"),
    "deposito_mensaje": ("manual_deposito_mensaje", "Mensaje para depósito"),
}
_ADDRESS = ("street_name", "street_number", "zip_code", "city_name", "transporte_id")


# --- What the box shows ------------------------------------------------------------------------------------------


def view(db: Session, usuario: Usuario, pedido_id: int) -> ShipmentsOut:
    pedido = ventas_fuera_pedidos.exigir_acceso(db, usuario, pedido_id)
    shipments = db.scalars(
        select(EtiquetaEnvio)
        .where(EtiquetaEnvio.sale_order_id == pedido.id)
        .order_by(EtiquetaEnvio.id)
        .execution_options(populate_existing=True)
    ).all()
    permisos = PermisosService(db)
    # The depot reads the box too, to scan the units: it neither loads shipments nor sees what the customer pays.
    enters_sales = permisos.tiene_permiso(usuario, PERMISO_VENTAS)
    can_load = (
        settings.SALE_SHIPMENTS_ENABLED
        and pedido.estado != ANULADO
        and enters_sales
        and permisos.tiene_permiso(usuario, PERMISO_CARGAR)
    )
    costs = costos_de_envios(db, shipments) if shipments and permisos.tiene_permiso(usuario, PERMISO_COSTO) else None
    others = {s.manual_cust_id for s in shipments} - {None, pedido.pricing_cust_id}
    names = dict(
        db.execute(
            select(OdooCliente.pricing_cust_id, OdooCliente.nombre).where(OdooCliente.pricing_cust_id.in_(others))
        )
        .tuples()
        .all()
    )
    active = [s for s in shipments if s.flag_envio is None]
    charged = [ln.shipment_id for ln in pedido.lineas if ln.shipment_id] if enters_sales else []
    charges = sale_shipping_charge.shown(db, charged)
    return ShipmentsOut(
        enabled=settings.SALE_SHIPMENTS_ENABLED,
        can_load=can_load,
        shows_charge=enters_sales,
        can_charge=can_load and sale_shipping_charge.is_open(db, pedido),
        shipments=[
            _shipment(
                s, can_load and _is_waiting(s), costs and costs[s.id], names.get(s.manual_cust_id), charges.get(s.id)
            )
            for s in shipments
        ],
        prefill=_prefill(db, pedido) if can_load else None,
        logisticas=_choices(db, Logistica, CarrierOut) if can_load else [],
        transportes=_choices(db, Transporte, TransportOut) if can_load else [],
        markup=_markup(pedido, [costs[s.id].costo for s in active])
        if costs and active and ventas_fuera_pedidos.ve_markup(db, usuario)
        else None,
    )


def _shipment(
    s: EtiquetaEnvio,
    can_correct: bool,
    cost: Optional[CostoEnvio],
    previous: Optional[str],
    charge: Optional[ChargeOut],
) -> ShipmentOut:
    return ShipmentOut(
        shipping_id=s.shipping_id,
        fecha_envio=s.fecha_envio,
        receiver_name=s.manual_receiver_name or "",
        phone=s.manual_phone or "",
        street_name=s.manual_street_name or "",
        street_number=s.manual_street_number or "",
        zip_code=s.manual_zip_code or "",
        city_name=s.manual_city_name or "",
        logistica_id=s.logistica_id,
        logistica=s.logistica and s.logistica.nombre,
        transporte_id=s.transporte_id,
        transporte=s.transporte and s.transporte.nombre,
        comment=s.manual_comment or "",
        deposito_mensaje=s.manual_deposito_mensaje or "",
        status=s.manual_status or READY,
        flag=s.flag_envio,
        flag_reason=s.flag_envio_motivo,
        scanned_at=s.pistoleado_at,
        can_correct=can_correct,
        previous_customer=previous if s.flag_envio is None else None,
        cost=cost and cost.costo,
        cost_source=(cost.fuente or FUENTE_DESCONOCIDO) if cost else None,
        charge=charge,
    )


def _choices(db: Session, model: type, out: type) -> list:
    return [out.model_validate(row) for row in db.scalars(select(model).where(model.activa).order_by(model.nombre))]


def _prefill(db: Session, pedido: VentaPedido) -> PrefillOut:
    """The customer's card, with what was corrected in Pricing."""
    card = db.scalar(
        select(TBCustomer).where(
            TBCustomer.comp_id == ventas_fuera_pedidos.COMP_ID, TBCustomer.cust_id == pedido.pricing_cust_id
        )
    )
    name = db.scalar(select(OdooCliente.nombre).where(OdooCliente.pricing_cust_id == pedido.pricing_cust_id))
    if card is None:
        return PrefillOut(receiver_name=name or "")
    street = (card.cust_address or "").strip()
    split = _STREET_AND_NUMBER.match(street)
    return PrefillOut(
        receiver_name=name or card.cust_name or "",
        phone=card.cust_cellphone or card.cust_phone1 or "",
        street_name=split[1] if split else street,
        street_number=split[2] if split else "",
        zip_code=(card.cust_zip or "").strip(),
        city_name=(card.cust_city or "").strip(),
    )


def _markup(pedido: VentaPedido, costs: list[Optional[Decimal]]) -> Optional[Decimal]:
    """The sale's markup with its shipments. A line without a cost is out of it, as always. The cost of a line that
    charges the shipping is the shipments' own, so theirs is counted once."""
    lines = [ln for ln in pedido.lineas if ln.unit_cost and ln.item_id not in ENVIOS]
    sold = [*lines, *(ln for ln in pedido.lineas if ln.item_id in ENVIOS)]
    if not sold or None in costs:
        return None
    return precios.markup(
        sum((ln.precio_neto * ln.cantidad for ln in sold), Decimal(0)),
        sum((ln.unit_cost * ln.cantidad for ln in lines), Decimal(0)) + sum(costs, Decimal(0)),
    )


def quote(
    db: Session, usuario: Usuario, pedido_id: int, zip_code: str, transporte_id: Optional[int], size: Optional[str]
) -> ChargeQuoteOut:
    """What the table says for an address that is being typed. `size`: the one that the person chose."""
    pedido = ventas_fuera_pedidos.exigir_acceso(db, usuario, pedido_id)
    zone = shipping_prices.zone_of(db, zip_code, transporte_id)
    own = shipping_prices.size_of(db, sale_shipping_charge.products_of(pedido.lineas))
    return ChargeQuoteOut(zone=zone, size=own, price=shipping_prices.price_of(db, zone, size or own))


def _is_waiting(s: EtiquetaEnvio) -> bool:
    """Nobody scanned it nor sent it, and it was not cancelled."""
    return s.flag_envio is None and not _is_on_its_way(s)


def _is_on_its_way(s: EtiquetaEnvio) -> bool:
    return bool(s.pistoleado_at or s.pistoleado_bultos) or (s.manual_status or READY) != READY


# --- What the operator asks for ----------------------------------------------------------------------------------


def load(db: Session, usuario: Usuario, pedido_id: int, data: NewShipmentIn) -> EtiquetaEnvio:
    """The caller commits. With the sale locked, so two at once do not make two shipments."""
    pedido = _take(db, usuario, pedido_id)
    active = db.scalar(
        select(func.count())
        .select_from(EtiquetaEnvio)
        .where(EtiquetaEnvio.sale_order_id == pedido.id, EtiquetaEnvio.flag_envio.is_(None))
    )
    if active > data.seen:
        raise CambioAjeno("Esta venta ya tiene un envío cargado. Fijate en la caja Envío antes de cargar otro.")
    _check_choices(db, data)
    shipment = manual_shipment.create(
        db,
        **{column: getattr(data, field) for field, (column, _) in _FIELDS.items()},
        manual_status=READY,
        manual_cust_id=pedido.pricing_cust_id,
        nombre_archivo="venta_por_fuera",
        creado_por_usuario_id=usuario.id,
        sale_order_id=pedido.id,
    )
    if data.asignar_igual:
        zonas_apagadas.anotar_aceptada(db, shipment, usuario.id)
    changes = _charge(db, pedido, shipment, data, usuario, new=True)
    document_history.record(
        db, SALES_ORDER, pedido.id, f"Cargó el envío {shipment.shipping_id}", user_id=usuario.id, changes=changes
    )
    return shipment


def correct(
    db: Session, usuario: Usuario, pedido_id: int, shipping_id: str, data: ShipmentIn
) -> tuple[EtiquetaEnvio, bool]:
    """The shipment, and whether its address changed. The caller commits."""
    pedido = _take(db, usuario, pedido_id)
    shipment = db.scalars(
        select(EtiquetaEnvio)
        .where(EtiquetaEnvio.shipping_id == shipping_id, EtiquetaEnvio.sale_order_id == pedido.id)
        .with_for_update(of=EtiquetaEnvio)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if shipment is None:
        raise CambioAjeno("Ese envío ya no está en esta venta: lo borraron en Envíos.")
    if not _is_waiting(shipment):
        raise CambioAjeno("Ese envío ya se pistoleó, salió o está cancelado: corregilo en Envíos.")
    _check_choices(db, data, shipment)
    before = {field: getattr(shipment, column) for field, (column, _) in _FIELDS.items()}
    after = {field: getattr(data, field) for field in _FIELDS}
    changed = [field for field in _FIELDS if (before[field] or None) != (after[field] or None)]
    zip_code = zonas_apagadas.cp_de_destino(db, shipment.transporte_id, shipment.manual_zip_code)
    if "logistica_id" in changed:
        marcar_origen_logistica(db, "manual", usuario_id=usuario.id)
    for field in changed:
        setattr(shipment, _FIELDS[field][0], after[field])
    elsewhere = zip_code != zonas_apagadas.cp_de_destino(db, shipment.transporte_id, shipment.manual_zip_code)
    if data.asignar_igual and elsewhere and "logistica_id" not in changed:
        zonas_apagadas.anotar_aceptada(db, shipment, usuario.id, anterior_id=shipment.logistica_id)
    # Somebody looked at it with the sale's customer of now on the screen.
    shipment.manual_cust_id = pedido.pricing_cust_id
    moved = any(field in changed for field in _ADDRESS)
    if moved:
        shipment.latitud = shipment.longitud = None
    db.flush()
    charged = _charge(db, pedido, shipment, data, usuario)
    if changed or charged:
        changes = [
            Change(
                label=_FIELDS[field][1], before=_shown(db, field, before[field]), after=_shown(db, field, after[field])
            )
            for field in changed
        ] + charged
        document_history.record(
            db, SALES_ORDER, pedido.id, f"Corrigió el envío {shipping_id}", user_id=usuario.id, changes=changes
        )
    db.flush()
    return shipment, moved


def _charge(
    db: Session, pedido: VentaPedido, shipment: EtiquetaEnvio, data: ShipmentIn, usuario: Usuario, *, new: bool = False
) -> list[Change]:
    try:
        return sale_shipping_charge.put(db, pedido, shipment, data.charge, usuario.id, new=new)
    except sale_shipping_charge.PriceNeeded as error:
        raise DatosInvalidos(str(error)) from error


def cancel_for_sale(db: Session, pedido_id: int, reason: str, user_id: int) -> int:
    """The sale was annulled. How many were cancelled; the ones on their way stay, and the sale says so."""
    shipments = db.scalars(
        select(EtiquetaEnvio)
        .where(EtiquetaEnvio.sale_order_id == pedido_id, EtiquetaEnvio.flag_envio.is_(None))
        .order_by(EtiquetaEnvio.id)
        .with_for_update(of=EtiquetaEnvio)
        .execution_options(populate_existing=True)
    ).all()
    waiting = [s for s in shipments if _is_waiting(s)]
    for s in waiting:
        s.flag_envio = CANCELLED
        s.flag_envio_motivo = f"Se anuló la venta N° {pedido_id}: {reason}"
        s.flag_envio_at = datetime.now(UTC)
        s.flag_envio_usuario_id = user_id
        document_history.record(db, SALES_ORDER, pedido_id, f"Se canceló el envío {s.shipping_id}", user_id=user_id)
    db.flush()
    return len(waiting)


def boxes_left(db: Session, pedido_id: int) -> bool:
    """Some shipment of the sale is on its way, or arrived."""
    shipments = select(EtiquetaEnvio).where(
        EtiquetaEnvio.sale_order_id == pedido_id, EtiquetaEnvio.flag_envio.is_(None)
    )
    return any(_is_on_its_way(s) for s in db.scalars(shipments))


def _take(db: Session, usuario: Usuario, pedido_id: int) -> VentaPedido:
    ventas_fuera_pedidos.exigir_acceso(db, usuario, pedido_id)
    if not settings.SALE_SHIPMENTS_ENABLED:
        raise CambioAjeno("Cargar envíos desde la venta todavía no está habilitado.")
    pedido = ventas_pedidos.tomar(db, pedido_id)
    if pedido.estado == ANULADO:
        raise CambioAjeno("Esa venta está anulada: no lleva envío.")
    return pedido


def _check_choices(db: Session, data: ShipmentIn, shipment: Optional[EtiquetaEnvio] = None) -> None:
    """In use, or the ones it already had."""
    for model, field, text in (
        (Logistica, "logistica_id", "Esa logística"),
        (Transporte, "transporte_id", "Ese transporte"),
    ):
        chosen = getattr(data, field)
        if chosen is None or (shipment is not None and getattr(shipment, field) == chosen):
            continue
        if not db.scalar(select(model.activa).where(model.id == chosen)):
            raise DatosInvalidos(f"{text} ya no está en uso. Elegí otra opción.")
    _check_zone(db, data, shipment)


def _check_zone(db: Session, data: ShipmentIn, shipment: Optional[EtiquetaEnvio]) -> None:
    """The carrier does that zone, already had this shipment for that place, or the person said to assign it anyway."""
    if data.logistica_id is None or data.asignar_igual:
        return
    zip_code = zonas_apagadas.cp_de_destino(db, data.transporte_id, data.zip_code)
    if shipment is not None and shipment.logistica_id == data.logistica_id:
        if zip_code == zonas_apagadas.cp_de_destino(db, shipment.transporte_id, shipment.manual_zip_code):
            return
    zonas_apagadas.preguntar_destino(db, data.logistica_id, zip_code)


def _shown(db: Session, field: str, value: object) -> Optional[str]:
    if not value:
        return None
    if field == "fecha_envio":
        return f"{value:%d/%m/%Y}"
    if field in ("logistica_id", "transporte_id"):
        model = Logistica if field == "logistica_id" else Transporte
        return db.scalar(select(model.nombre).where(model.id == value))
    return str(value)


# --- What the depot has ------------------------------------------------------------------------------------------


def is_for_the_depot() -> ColumnElement[bool]:
    """SQL: every shipment but the ones of an annulled sale. Of those, only what is on its way and nobody took out of
    circulation, and what was scanned whole."""
    on_its_way = or_(
        func.coalesce(EtiquetaEnvio.pistoleado_bultos, "") != "",
        func.coalesce(func.nullif(EtiquetaEnvio.manual_status, ""), READY) != READY,
    )
    return or_(can_be_scanned(), and_(EtiquetaEnvio.flag_envio.is_(None), on_its_way))


def can_be_scanned() -> ColumnElement[bool]:
    """SQL: every shipment but the ones of an annulled sale, also the packages that one on its way still lacks. One that
    was scanned whole reads as scanned."""
    annulled = (
        exists()
        .where(VentaPedido.id == EtiquetaEnvio.sale_order_id, VentaPedido.estado == ANULADO)
        .correlate(EtiquetaEnvio)
    )
    return or_(EtiquetaEnvio.sale_order_id.is_(None), EtiquetaEnvio.pistoleado_at.is_not(None), ~annulled)


def take_for_scan(db: Session, shipment: EtiquetaEnvio) -> bool:
    """Whether it may be scanned. One of a sale is locked and read again, so that a scan and an annulment at the same
    time do not leave it scanned and cancelled."""
    if shipment.sale_order_id is None:
        return True
    db.refresh(shipment, with_for_update={"of": EtiquetaEnvio})
    return bool(db.scalar(select(can_be_scanned()).where(EtiquetaEnvio.id == shipment.id)))


# --- What is done to it in Envíos --------------------------------------------------------------------------------


def is_invoiced() -> ColumnElement[bool]:
    """SQL: the shipment's sale has an invoice that was issued and not wholly credited (`ventas_pedidos.acreditadas`)."""
    invoice = aliased(VentaDocumento)
    return (
        exists()
        .where(invoice.pedido_id == EtiquetaEnvio.sale_order_id, invoice.clase == FACTURA, invoice.estado == EMITIDO)
        .where(~ventas_pedidos.is_credited(invoice))
        .correlate(EtiquetaEnvio)
    )


def hold_sales(db: Session, shipping_ids: Iterable[str]) -> None:
    """Before touching them in Envíos: their sales locked first, in the same order as from the sale."""
    sale_ids = db.scalars(
        select(EtiquetaEnvio.sale_order_id)
        .where(EtiquetaEnvio.shipping_id.in_(list(shipping_ids)), EtiquetaEnvio.sale_order_id.is_not(None))
        .distinct()
        .order_by(EtiquetaEnvio.sale_order_id)
    ).all()
    for sale_id in sale_ids:
        ventas_pedidos.tomar(db, sale_id)


def note_flag(
    db: Session, shipping_ids: Iterable[str], flag: Optional[str], reason: Optional[str], user_id: int
) -> set[int]:
    """Marked, or no longer, in Envíos: what the sale charged for it goes, or comes back. The caller took the sales
    (`hold_sales`), commits, and publishes the ones that this returns."""
    done = f"Marcó como {_FLAGS.get(flag, flag)} el envío" if flag else "Volvió a poner en circuito el envío"
    return _note(db, shipping_ids, done, user_id, f". {reason}" if flag and reason else "", back=not flag)


def note_deleted(db: Session, shipping_ids: Iterable[str], user_id: int) -> set[int]:
    """Before deleting them in Envíos. As `note_flag`."""
    return _note(db, shipping_ids, "Borró en Envíos el envío", user_id)


def _note(
    db: Session, shipping_ids: Iterable[str], done: str, user_id: int, tail: str = "", *, back: bool = False
) -> set[int]:
    db.flush()
    shipments = db.scalars(
        select(EtiquetaEnvio)
        .where(EtiquetaEnvio.shipping_id.in_(list(shipping_ids)), EtiquetaEnvio.sale_order_id.is_not(None))
        .order_by(EtiquetaEnvio.id)
    ).all()
    for s in shipments:
        sale = db.get_one(VentaPedido, s.sale_order_id)
        changes = (
            sale_shipping_charge.bring_back(db, sale, s) if back else sale_shipping_charge.take_out(db, sale, [s.id])
        )
        document_history.record(
            db, SALES_ORDER, sale.id, f"{done} {s.shipping_id}{tail}", user_id=user_id, changes=changes
        )
    return {s.sale_order_id for s in shipments}


def publish(sale_ids: Iterable[int]) -> None:
    for sale_id in sale_ids:
        document_history.publish(SALES_ORDER, sale_id)
