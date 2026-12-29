"""The screen "Seriar productos" (odoo-roadmap I, capture 1): which purchases wait for serials, and one of them.

OFF until `serials.since` holds a date (`scripts/serials_switch`). It takes the purchases that were not controlled yet
that day, which are written down then (`serials.open_purchases`), and the ones counted since: the units of the others
have their serial in GBP, and nobody scans them again, even if GBP reopens one for a moment. A purchase without an order of
GBP has no lines, so nobody knows how many units of each product came: it can't be serialised.

The orders made in Pricing (`NewOrder`) come in by the same rules, always with lines. Until the migration they have only
trial products, and only who can use those sees them (`sees_new`): the callers say it with `new`.

With «trial» after the date it is on only for the trial products: a purchase that brings none of them is as with it off.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Optional, Union
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Row, Select, Subquery, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.configuracion import Configuracion
from app.models.operador import Operador
from app.models.operador_config_tab import OperadorConfigTab
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.proveedor import Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.serial_unit import SerialUnit
from app.models.supplier_order import (
    CONTROLLED,
    COUNT,
    RECEIVED,
    SupplierOrder,
    SupplierOrderLine,
    SupplierOrderReceipt,
    TrialSupplier,
)
from app.models.tb_item import TBItem
from app.models.trial_product import FIRST_TRIAL_ITEM
from app.models.usuario import Usuario
from app.schemas.serial_units import PurchaseOut, PurchasesOut, PurchaseSummary, SerialLineOut, UnitOut, WaitingProduct
from app.services import serial_units, trial_products
from app.services.combos.componentes import exigir_combos_disponibles
from app.services.permisos_service import PermisosService
from app.services.serial_units import LineUnits, NewOrder, Purchase, PurchaseLine, SerialsRefused

PERMISSION = "deposito.load_serials"
SINCE = "serials.since"
OPEN = "serials.open_purchases"
# Apart: a version from before the new orders reads the other one as numbers.
OPEN_NEW = "serials.open_supplier_orders"
PIN_TAB = ("scan", "/seriar-productos")
MAX_PURCHASES = 100
_SINCE_IS = "Seriar productos: desde qué día se cargan series en Pricing. Con «trial», solo de prueba. Vacío = apagado."
_ONLY_TRIAL = "trial"
_WRITTEN = re.compile(rf"(?P<day>[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})(?P<only> {_ONLY_TRIAL})?")
_OFF = "La carga de series todavía no está encendida"
_NOT_COUNTED = "Depósito todavía no contó esta compra"
_FROM_BEFORE = "Esta compra ya estaba controlada cuando se encendió la carga"
_NO_ORDER = (
    "Esta compra no tiene orden en GBP: no se sabe cuántas unidades llegaron de cada producto, y no se puede seriar"
)


class SerialsOff(Exception):
    """Nobody has turned it on, or that purchase is from before."""


class OtherWay(Exception):
    """It is on for everything and it was asked for the trial products only, or the other way round."""


@dataclass(frozen=True)
class Switch:
    """Turned on: from which day, and whether only for the trial products. Then everything that is real goes on as with
    it off, purchase by purchase (`on_for`) and sale by sale (`sale_units`)."""

    since: date
    only_trial: bool


def switch(db: Session) -> Optional[Switch]:
    """None while it is off."""
    return _read(db, select(Configuracion.valor).where(Configuracion.clave == SINCE))


def switch_until_saved(db: Session) -> Optional[Switch]:
    """`switch`, and nobody turns it off until the caller commits: `turn_off` waits, and then sees what was saved. The
    first lock the caller takes. The ones that load or scan don't wait for each other."""
    return _read(db, select(Configuracion.valor).where(Configuracion.clave == SINCE).with_for_update(read=True))


def _read(db: Session, query: Select) -> Optional[Switch]:
    """A value that is not one of the two it is written with is off: it never turns it on for the real ones."""
    written = _WRITTEN.fullmatch(db.scalar(query) or "")
    if written is None:
        return None
    try:
        return Switch(date.fromisoformat(written["day"]), written["only"] is not None)
    except ValueError:  # a day that doesn't exist
        return None


def since(db: Session) -> Optional[date]:
    """The day it was turned on, for everything or not; None while it is off."""
    on = switch(db)
    return on and on.since


def sees_new(db: Session, user: Usuario) -> bool:
    """The orders made in Pricing, as in their own screens."""
    return PermisosService(db).tiene_permiso(user, trial_products.PERMISSION)


def on_for(db: Session, pedido_id: Purchase) -> bool:
    """It is on for that purchase: with it only for the trial products, not for a real one."""
    on = switch(db)
    if on is None or not on.only_trial or isinstance(pedido_id, NewOrder):  # the new ones have only trial products
        return on is not None
    return bool(db.scalar(select(_of_trial_products()).where(PedidoCompra.id == pedido_id)))


def _of_trial_products() -> ColumnElement[bool]:
    """The purchase brings trial products: in its orders, or already counted."""
    ordered = (
        select(PurchaseOrderDetail.pod_id)
        .outerjoin(
            PedidoCompraOc,
            and_(
                PedidoCompraOc.oc_comp_id == PurchaseOrderDetail.comp_id,
                PedidoCompraOc.oc_bra_id == PurchaseOrderDetail.bra_id,
                PedidoCompraOc.oc_poh_id == PurchaseOrderDetail.poh_id,
            ),
        )
        .where(
            PurchaseOrderDetail.item_id >= FIRST_TRIAL_ITEM,
            or_(
                PedidoCompraOc.pedido_id == PedidoCompra.id,
                and_(
                    PedidoCompra.oc_comp_id == PurchaseOrderDetail.comp_id,
                    PedidoCompra.oc_bra_id == PurchaseOrderDetail.bra_id,
                    PedidoCompra.oc_poh_id == PurchaseOrderDetail.poh_id,
                ),
            ),
        )
        .correlate(PedidoCompra)
    )
    counted = select(PedidoCompraIngreso.id).where(
        PedidoCompraIngreso.pedido_id == PedidoCompra.id, PedidoCompraIngreso.item_id >= FIRST_TRIAL_ITEM
    )
    return or_(ordered.exists(), counted.correlate(PedidoCompra).exists())


def turn_on(db: Session, day: Optional[date] = None, only_trial: bool = False) -> None:
    """From that day, or from today; `only_trial`: only for the trial products. Already on, it keeps its day and its
    purchases, or the ones being loaded would leave the screen. `OtherWay`: it is on the other way, and only turning it
    off settles what was waiting. The caller commits."""
    on = switch(db)
    if on is not None and on.only_trial != only_trial:
        raise OtherWay
    started = on and on.since
    if started is None:
        counted = _counted()
        still_open = db.scalars(
            select(PedidoCompra.id)
            .join(counted, counted.c.pedido_id == PedidoCompra.id)
            .where(PedidoCompra.estado != "controlado")
            .order_by(PedidoCompra.id)
        )
        _write(
            db,
            OPEN,
            ",".join(map(str, still_open)),
            "Seriar productos: las compras contadas y sin controlar cuando se encendió.",
        )
        counted = _counted_new()
        still_open = db.scalars(
            select(SupplierOrder.id)
            .join(counted, counted.c.order_id == SupplierOrder.id)
            .where(SupplierOrder.reception != CONTROLLED)
            .order_by(SupplierOrder.id)
        )
        _write(
            db,
            OPEN_NEW,
            ",".join(map(str, still_open)),
            "Seriar productos: las compras nuevas contadas y sin controlar cuando se encendió.",
        )
    day = day or started or datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()
    _write(db, SINCE, f"{day} {_ONLY_TRIAL}" if only_trial else day.isoformat(), _SINCE_IS)


def turn_off(db: Session) -> list[Purchase]:
    """The serials loaded stay. Returns the purchases that were waiting for theirs, or half counted, for the caller to
    settle them by the count alone (`serials_switch`). The caller commits."""
    waiting_ids: list[Purchase] = []
    if (start := since(db)) is not None:
        counted = _counted()
        waiting_ids = list(
            db.scalars(
                select(PedidoCompra.id)
                .join(counted, counted.c.pedido_id == PedidoCompra.id)
                .where(PedidoCompra.estado == "recibido", _of_this_screen(db, start, counted))
                .order_by(PedidoCompra.id)
            )
        )
        counted = _counted_new()
        waiting_ids += map(
            NewOrder,
            db.scalars(
                select(SupplierOrder.id)
                .join(counted, counted.c.order_id == SupplierOrder.id)
                .where(SupplierOrder.reception == RECEIVED, _new_of_this_screen(db, start, counted))
                .order_by(SupplierOrder.id)
            ),
        )
    _write(db, SINCE, "", _SINCE_IS)
    return waiting_ids


def _write(db: Session, key: str, value: str, description: str) -> None:
    db.merge(Configuracion(clave=key, valor=value, descripcion=description, tipo="string"))
    db.flush()


def purchases(db: Session, query: str = "", new: bool = False) -> PurchasesOut:
    """The purchases with some unit without its serial, the last to arrive first. Searching also finds the finished ones,
    to correct a serial. `new`: also the orders made in Pricing."""
    start = since(db)
    if start is None:
        return PurchasesOut(enabled=False, purchases=[])
    exigir_combos_disponibles(db)
    pending, counted = serial_units.pending_by_purchase(finished=bool(query)), _counted()
    rows = select(PedidoCompra, Proveedor.nombre, counted.c.first, pending.c.products, pending.c.missing).join(
        Proveedor, Proveedor.id == PedidoCompra.proveedor_id
    )
    rows = rows.join(pending, pending.c.pedido_id == PedidoCompra.id).join(
        counted, counted.c.pedido_id == PedidoCompra.id
    )
    rows = rows.where(_of_this_screen(db, start, counted))
    if query:
        rows = rows.where(
            or_(
                PedidoCompra.numero.icontains(query, autoescape=True),
                Proveedor.nombre.icontains(query, autoescape=True),
            )
        )
    found = db.execute(rows.order_by(counted.c.first.desc(), PedidoCompra.id.desc()).limit(MAX_PURCHASES + 1)).all()
    if new:
        found = sorted([*found, *_new_orders(db, start, query, pending)], key=lambda row: row.first, reverse=True)
    return PurchasesOut(
        enabled=True,
        purchases=[
            PurchaseSummary(**_head(order, supplier, first), products=products, missing=missing)
            for order, supplier, first, products, missing in found[:MAX_PURCHASES]
        ],
        more=len(found) > MAX_PURCHASES,
    )


def _new_orders(db: Session, start: date, query: str, pending: Subquery) -> Sequence[Row]:
    counted = _counted_new()
    rows = (
        select(SupplierOrder, TrialSupplier.name, counted.c.first, pending.c.products, pending.c.missing)
        .join(TrialSupplier, TrialSupplier.id == SupplierOrder.supplier_id)
        .join(pending, pending.c.supplier_order_id == SupplierOrder.id)
        .join(counted, counted.c.order_id == SupplierOrder.id)
        .where(_new_of_this_screen(db, start, counted))
    )
    if query:
        rows = rows.where(
            or_(
                SupplierOrder.number.icontains(query, autoescape=True),
                TrialSupplier.name.icontains(query, autoescape=True),
            )
        )
    return db.execute(rows.order_by(counted.c.first.desc(), SupplierOrder.id.desc()).limit(MAX_PURCHASES + 1)).all()


def waiting(db: Session, item_ids: Optional[Sequence[int]] = None, new: bool = False) -> list[LineUnits]:
    """The lines of this screen's purchases with units without serial."""
    start, counted = since(db), _counted()
    if start is None:
        raise SerialsOff(_OFF)
    ours = select(PedidoCompra.id).join(counted, counted.c.pedido_id == PedidoCompra.id)
    ours, orders = ours.where(_of_this_screen(db, start, counted)), None
    if new:
        counted = _counted_new()
        orders = select(SupplierOrder.id).join(counted, counted.c.order_id == SupplierOrder.id)
        orders = orders.where(_new_of_this_screen(db, start, counted))
    return serial_units.waiting(db, ours, orders, item_ids)


def products(db: Session, query: str = "", new: bool = False) -> list[WaitingProduct]:
    """The products with units without serial, by name; `query` is a piece of the name or the EAN."""
    missing: dict[int, int] = defaultdict(int)
    for units in waiting(db, new=new):
        missing[units.line.item_id] += units.pending
    rows = select(TBItem.item_id, TBItem.item_code, TBItem.item_desc).where(
        TBItem.item_id.in_(missing), TBItem.comp_id == 1
    )
    if query:
        rows = rows.where(
            or_(TBItem.item_code.icontains(query, autoescape=True), TBItem.item_desc.icontains(query, autoescape=True))
        )
    trial = [
        (item_id, code, name)
        for item_id, (code, name) in sorted(trial_products.names(db, missing).items())
        if query.lower() in f"{code} {name}".lower()
    ]
    real = db.execute(rows.order_by(TBItem.item_desc, TBItem.item_id).limit(MAX_PURCHASES)).tuples()
    return [
        WaitingProduct(item_id=item_id, code=code or str(item_id), name=name or str(item_id), missing=missing[item_id])
        for item_id, code, name in [*trial, *real]
    ]


def purchase(db: Session, pedido_id: Purchase, new: bool = False) -> PurchaseOut:
    """Its lines that need a serial, each with the ones it has. `SerialsOff` when it is not of this screen."""
    counted, start = _counted(), since(db)
    if start is None:
        raise SerialsOff(_OFF)
    if isinstance(pedido_id, NewOrder):
        return _out(db, pedido_id, _new_order(db, pedido_id, start) if new else None)
    row = db.execute(
        select(PedidoCompra, Proveedor.nombre, counted.c.first, _of_this_screen(db, start, counted))
        .join(Proveedor, Proveedor.id == PedidoCompra.proveedor_id)
        .outerjoin(counted, counted.c.pedido_id == PedidoCompra.id)
        .where(PedidoCompra.id == pedido_id)
    ).first()
    if row is None:
        raise SerialsOff("Esa compra no existe")
    if not on_for(db, pedido_id):
        raise SerialsOff(_OFF)
    *head, ours = row
    if row.first is None:
        raise SerialsOff(_NO_ORDER if row.PedidoCompra.oc_poh_id is None else _NOT_COUNTED)
    if not ours:
        raise SerialsOff(f"{_FROM_BEFORE}: sus series están en GBP")
    return _out(db, pedido_id, head)


def _new_order(db: Session, order: NewOrder, start: date) -> Optional[list]:
    """What its head says; None if it doesn't exist."""
    counted = _counted_new()
    row = db.execute(
        select(SupplierOrder, TrialSupplier.name, counted.c.first, _new_of_this_screen(db, start, counted))
        .join(TrialSupplier, TrialSupplier.id == SupplierOrder.supplier_id)
        .outerjoin(counted, counted.c.order_id == SupplierOrder.id)
        .where(SupplierOrder.id == order.id)
    ).first()
    if row is None:
        return None
    *head, ours = row
    if row.first is None:
        raise SerialsOff(_NOT_COUNTED)
    if not ours:
        raise SerialsOff(_FROM_BEFORE)
    return head


def _out(db: Session, one: Purchase, head: Optional[list]) -> PurchaseOut:
    if head is None:
        raise SerialsOff("Esa compra no existe")
    lines = _lines(db, serial_units.of_purchase(db, one, only_with_serial=True))
    return PurchaseOut(
        **_head(*head), products=len(lines), missing=sum(max(line.pending, 0) for line in lines), lines=lines
    )


def takes(db: Session, pedido_id: Purchase) -> bool:
    """It is on, and that purchase's serials are loaded here. One nobody counted yet will be, unless it is controlled
    (GBP counted it, and has its serials) or has no order of GBP."""
    start = since(db)
    if start is None or not on_for(db, pedido_id):
        return False
    if isinstance(pedido_id, NewOrder):
        counted = _counted_new()
        to_count = and_(counted.c.first.is_(None), SupplierOrder.reception.is_distinct_from(CONTROLLED))
        return bool(
            db.scalar(
                select(or_(to_count, func.coalesce(_new_of_this_screen(db, start, counted), False)))
                .select_from(SupplierOrder)
                .outerjoin(counted, counted.c.order_id == SupplierOrder.id)
                .where(SupplierOrder.id == pedido_id.id)
            )
        )
    counted = _counted()
    to_count = and_(counted.c.first.is_(None), PedidoCompra.estado != "controlado", PedidoCompra.oc_poh_id.is_not(None))
    return bool(
        db.scalar(
            select(or_(to_count, func.coalesce(_of_this_screen(db, start, counted), False)))
            .select_from(PedidoCompra)
            .outerjoin(counted, counted.c.pedido_id == PedidoCompra.id)
            .where(PedidoCompra.id == pedido_id)
        )
    )


def pending(db: Session, pedido_id: Purchase) -> int:
    """Units that arrived in the purchase and still have no serial; none when they are not loaded here."""
    if not takes(db, pedido_id):
        return 0
    return sum(max(units.pending, 0) for units in serial_units.of_purchase(db, pedido_id, only_with_serial=True))


def check_operator(db: Session, operador_id: Optional[int]) -> None:
    """Whoever scans says who they are with their PIN, while the screen asks for it (Operaciones, Configuración)."""
    if operador_id is not None:
        if not db.scalar(select(Operador.activo).where(Operador.id == operador_id)):
            raise SerialsRefused("Ese operador no está activo. Ingresá el PIN de nuevo")
        return
    tab, path = PIN_TAB
    if db.scalar(
        select(OperadorConfigTab.activo).where(OperadorConfigTab.tab_key == tab, OperadorConfigTab.page_path == path)
    ):
        raise SerialsRefused("Falta el PIN del operador")


def take_out(db: Session, unit_id: int, user: Usuario, operador_id: Optional[int]) -> Purchase:
    """Returns the purchase it goes back to "falta seriar" on."""
    if since(db) is None:
        raise SerialsOff("La carga de series está apagada")
    unit = serial_units.take_out(db, unit_id, user, operador_id)
    of = serial_units.line_of(unit).purchase
    if of is None:
        raise SerialsRefused("La compra de esa serie ya no existe")
    if not on_for(db, of):
        raise SerialsOff("La carga de series está apagada")
    return of


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, ZoneInfo(BUSINESS_TIMEZONE))


def _of_this_screen(db: Session, start: date, counted: Subquery) -> ColumnElement[bool]:
    """It was not controlled when this was turned on: it was written down then, something was counted since, or it
    already had serials loaded here. Its state of now says nothing: GBP can reopen an old one."""
    ours = or_(
        PedidoCompra.id.in_(_open(db, OPEN)),
        counted.c.last >= _midnight(start),
        exists().where(SerialUnit.pedido_id == PedidoCompra.id),
    )
    on = switch(db)
    return and_(ours, _of_trial_products()) if on and on.only_trial else ours


def _new_of_this_screen(db: Session, start: date, counted: Subquery) -> ColumnElement[bool]:
    """The same for the orders made in Pricing."""
    return or_(
        SupplierOrder.id.in_(_open(db, OPEN_NEW)),
        counted.c.last >= _midnight(start),
        exists().where(SerialUnit.supplier_order_id == SupplierOrder.id),
    )


def _open(db: Session, key: str) -> list[int]:
    """The ones written down when it was turned on."""
    written = db.scalar(select(Configuracion.valor).where(Configuracion.clave == key)) or ""
    return [int(i) for i in written.split(",") if i]


def _counted_new() -> Subquery:
    line, receipt = SupplierOrderLine, SupplierOrderReceipt
    return (
        select(line.order_id, func.min(receipt.created_at).label("first"), func.max(receipt.created_at).label("last"))
        .join(receipt, receipt.line_id == line.id)
        .where(receipt.step == COUNT)
        .group_by(line.order_id)
        .subquery()
    )


def _counted() -> Subquery:
    """When Depósito counted each purchase by product: the first time and the last."""
    ingreso = PedidoCompraIngreso
    return (
        select(
            ingreso.pedido_id, func.min(ingreso.created_at).label("first"), func.max(ingreso.created_at).label("last")
        )
        .where(ingreso.pod_id.is_not(None))
        .group_by(ingreso.pedido_id)
        .subquery()
    )


def _head(order: Union[PedidoCompra, SupplierOrder], supplier: str, first: datetime) -> dict:
    new = isinstance(order, SupplierOrder)
    return {
        "id": serial_units.name_of(NewOrder(order.id) if new else order.id),
        "number": order.number if new else order.numero,
        "supplier": supplier,
        "arrived_on": first.astimezone(ZoneInfo(BUSINESS_TIMEZONE)).date(),
        "state": order.reception if new else order.estado,
    }


def _lines(db: Session, counted: Sequence[LineUnits]) -> list[SerialLineOut]:
    if not counted:
        return []
    items = {units.line.item_id for units in counted}
    names = {
        item_id: (code, name)
        for item_id, code, name in db.execute(
            select(TBItem.item_id, TBItem.item_code, TBItem.item_desc).where(
                TBItem.item_id.in_(items), TBItem.comp_id == 1
            )
        )
    } | trial_products.names(db, items)
    units: dict[PurchaseLine, list[UnitOut]] = defaultdict(list)
    for unit in db.scalars(
        select(SerialUnit)
        .where(serial_units.came_on(counted[0].line.purchase), SerialUnit.removed_at.is_(None))
        .order_by(SerialUnit.id)
    ):
        units[serial_units.line_of(unit)].append(UnitOut(id=unit.id, serial=unit.serial))
    out = []
    for line in counted:
        code, name = names.get(line.line.item_id, (None, None))
        out.append(
            SerialLineOut(
                **line.line._asdict(),
                code=code or str(line.line.item_id),
                name=name or str(line.line.item_id),
                arrived=line.arrived,
                pending=line.pending,
                units=units[line.line],
            )
        )
    return out
