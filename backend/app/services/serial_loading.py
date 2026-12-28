"""The screen "Seriar productos" (odoo-roadmap I, capture 1): which purchases wait for serials, and one of them.

OFF until `serials.since` holds a date (`scripts/serials_switch`). It takes the purchases that were not controlled yet
that day, which are written down then (`serials.open_purchases`), and the ones counted since: the units of the others
have their serial in GBP, and nobody scans them again, even if GBP reopens one for a moment. A purchase without an order of
GBP has no lines, so nobody knows how many units of each product came: it can't be serialised.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Select, Subquery, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.configuracion import Configuracion
from app.models.operador import Operador
from app.models.operador_config_tab import OperadorConfigTab
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.proveedor import Proveedor
from app.models.serial_unit import SerialUnit
from app.models.tb_item import TBItem
from app.models.usuario import Usuario
from app.schemas.serial_units import PurchaseOut, PurchasesOut, PurchaseSummary, SerialLineOut, UnitOut, WaitingProduct
from app.services import serial_units
from app.services.combos.componentes import exigir_combos_disponibles
from app.services.serial_units import LineUnits, PurchaseLine, SerialsRefused

PERMISSION = "deposito.load_serials"
SINCE = "serials.since"
OPEN = "serials.open_purchases"
PIN_TAB = ("scan", "/seriar-productos")
MAX_PURCHASES = 100
_SINCE_IS = "Seriar productos: desde qué día se cargan series en Pricing. Vacío = apagado."
_OFF = "La carga de series todavía no está encendida"
_NO_ORDER = (
    "Esta compra no tiene orden en GBP: no se sabe cuántas unidades llegaron de cada producto, y no se puede seriar"
)


class SerialsOff(Exception):
    """Nobody has turned it on, or that purchase is from before."""


def since(db: Session) -> Optional[date]:
    """The day it was turned on; None while it is off."""
    return _day(db, select(Configuracion.valor).where(Configuracion.clave == SINCE))


def since_until_saved(db: Session) -> Optional[date]:
    """`since`, and nobody turns it off until the caller commits: `turn_off` waits, and then sees what was saved. The
    first lock the caller takes. The ones that load or scan don't wait for each other."""
    return _day(db, select(Configuracion.valor).where(Configuracion.clave == SINCE).with_for_update(read=True))


def _day(db: Session, query: Select) -> Optional[date]:
    value = db.scalar(query)
    return date.fromisoformat(value) if value else None


def turn_on(db: Session, day: Optional[date] = None) -> None:
    """From that day, or from today. Already on, it keeps its day and its purchases, or the ones being loaded would leave
    the screen. The caller commits."""
    started = since(db)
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
    day = day or started or datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()
    _write(db, SINCE, day.isoformat(), _SINCE_IS)


def turn_off(db: Session) -> list[int]:
    """The serials loaded stay. Returns the purchases that were waiting for theirs, or half counted, for the caller to
    settle them by the count alone (`recepcion_service.settle_without_serials`). The caller commits."""
    waiting_ids: list[int] = []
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
    _write(db, SINCE, "", _SINCE_IS)
    return waiting_ids


def _write(db: Session, key: str, value: str, description: str) -> None:
    db.merge(Configuracion(clave=key, valor=value, descripcion=description, tipo="string"))
    db.flush()


def purchases(db: Session, query: str = "") -> PurchasesOut:
    """The purchases with some unit without its serial, the last to arrive first. Searching also finds the finished ones,
    to correct a serial."""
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
    return PurchasesOut(
        enabled=True,
        purchases=[
            PurchaseSummary(**_head(order, supplier, first), products=products, missing=missing)
            for order, supplier, first, products, missing in found[:MAX_PURCHASES]
        ],
        more=len(found) > MAX_PURCHASES,
    )


def waiting(db: Session, item_ids: Optional[Sequence[int]] = None) -> list[LineUnits]:
    """The lines of this screen's purchases with units without serial."""
    start, counted = since(db), _counted()
    if start is None:
        raise SerialsOff(_OFF)
    ours = select(PedidoCompra.id).join(counted, counted.c.pedido_id == PedidoCompra.id)
    return serial_units.waiting(db, ours.where(_of_this_screen(db, start, counted)), item_ids)


def products(db: Session, query: str = "") -> list[WaitingProduct]:
    """The products with units without serial, by name; `query` is a piece of the name or the EAN."""
    missing: dict[int, int] = defaultdict(int)
    for units in waiting(db):
        missing[units.line.item_id] += units.pending
    rows = select(TBItem.item_id, TBItem.item_code, TBItem.item_desc).where(
        TBItem.item_id.in_(missing), TBItem.comp_id == 1
    )
    if query:
        rows = rows.where(
            or_(TBItem.item_code.icontains(query, autoescape=True), TBItem.item_desc.icontains(query, autoescape=True))
        )
    return [
        WaitingProduct(item_id=item_id, code=code or str(item_id), name=name or str(item_id), missing=missing[item_id])
        for item_id, code, name in db.execute(rows.order_by(TBItem.item_desc, TBItem.item_id).limit(MAX_PURCHASES))
    ]


def purchase(db: Session, pedido_id: int) -> PurchaseOut:
    """Its lines that need a serial, each with the ones it has. `SerialsOff` when it is not of this screen."""
    counted, start = _counted(), since(db)
    if start is None:
        raise SerialsOff(_OFF)
    row = db.execute(
        select(PedidoCompra, Proveedor.nombre, counted.c.first, _of_this_screen(db, start, counted))
        .join(Proveedor, Proveedor.id == PedidoCompra.proveedor_id)
        .outerjoin(counted, counted.c.pedido_id == PedidoCompra.id)
        .where(PedidoCompra.id == pedido_id)
    ).first()
    if row is None:
        raise SerialsOff("Esa compra no existe")
    *head, ours = row
    if row.first is None:
        raise SerialsOff(_NO_ORDER if row.PedidoCompra.oc_poh_id is None else "Depósito todavía no contó esta compra")
    if not ours:
        raise SerialsOff("Esta compra ya estaba controlada cuando se encendió la carga: sus series están en GBP")
    lines = _lines(db, serial_units.of_purchase(db, pedido_id, only_with_serial=True))
    return PurchaseOut(
        **_head(*head), products=len(lines), missing=sum(max(line.pending, 0) for line in lines), lines=lines
    )


def takes(db: Session, pedido_id: int) -> bool:
    """It is on, and that purchase's serials are loaded here."""
    start = since(db)
    if start is None:
        return False
    counted = _counted()
    return bool(
        db.scalar(
            select(func.coalesce(_of_this_screen(db, start, counted), False))
            .select_from(PedidoCompra)
            .outerjoin(counted, counted.c.pedido_id == PedidoCompra.id)
            .where(PedidoCompra.id == pedido_id)
        )
    )


def pending(db: Session, pedido_id: int) -> int:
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


def take_out(db: Session, unit_id: int, user: Usuario, operador_id: Optional[int]) -> int:
    """Returns the purchase it goes back to "falta seriar" on."""
    if since(db) is None:
        raise SerialsOff("La carga de series está apagada")
    unit = serial_units.take_out(db, unit_id, user, operador_id)
    if unit.pedido_id is None:
        raise SerialsRefused("La compra de esa serie ya no existe")
    return unit.pedido_id


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, ZoneInfo(BUSINESS_TIMEZONE))


def _of_this_screen(db: Session, start: date, counted: Subquery) -> ColumnElement[bool]:
    """It was not controlled when this was turned on: it was written down then, something was counted since, or it
    already had serials loaded here. Its state of now says nothing: GBP can reopen an old one."""
    still_open = db.scalar(select(Configuracion.valor).where(Configuracion.clave == OPEN)) or ""
    return or_(
        PedidoCompra.id.in_([int(i) for i in still_open.split(",") if i]),
        counted.c.last >= _midnight(start),
        exists().where(SerialUnit.pedido_id == PedidoCompra.id),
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


def _head(order: PedidoCompra, supplier: str, first: datetime) -> dict:
    return {
        "id": order.id,
        "number": order.numero,
        "supplier": supplier,
        "arrived_on": first.astimezone(ZoneInfo(BUSINESS_TIMEZONE)).date(),
        "state": order.estado,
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
    }
    units: dict[PurchaseLine, list[UnitOut]] = defaultdict(list)
    for unit in db.scalars(
        select(SerialUnit)
        .where(SerialUnit.pedido_id == counted[0].line.pedido_id, SerialUnit.removed_at.is_(None))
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
