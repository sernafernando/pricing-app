"""Receiving the orders made in Pricing (odoo-roadmap N, PR 4). The steps are those of today's Depósito, copied and not
shared:

1. It arrives, in parts or whole ("Marcar pedido como recibido completo"), only once it is paid or on account.
2. It is counted: all of it is "controlado"; if something is missing, somebody says what and follows it.
3. With "Seriar productos" on, what was counted waits for its serials: it is "controlado" with the last one.

It moves no money: with units missing, the order and what is owed stay as they were. Every step takes the order's row
first, and then its lines. The caller commits.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, NamedTuple

from fastapi import HTTPException, status
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.models.notificacion import EstadoNotificacion, Notificacion, SeveridadNotificacion
from app.models.supplier_order import (
    APPROVED,
    ARRIVAL,
    CONTROLLED,
    COUNT,
    MISSING,
    ON_ACCOUNT,
    RECEIVED,
    SupplierOrder,
    SupplierOrderLine,
    SupplierOrderReceipt,
)
from app.models.usuario import Usuario
from app.schemas.supplier_order import CountIn, UnitsIn
from app.services import serial_loading, serial_units, supplier_order_odoo, supplier_orders, trial_products
from app.services.notificacion_service import resolver_usuarios_con_algun_permiso
from app.services.notificacion_suscripciones import esta_silenciada
from app.services.permisos_service import PermisosService

RECEIVE = "deposito.recibir_mercaderia"
UNDO_WITH_SERIALS = "deposito.undo_control_with_serials"
MANAGE = "administracion.gestionar_ordenes_compra"
# Kinds of their own: today's `compras.faltantes` looks for its order among today's.
NOTICE = "compras.nuevas_faltantes"
NOTICE_RESOLVED = "compras.nuevas_faltantes_resuelto"
MUTED_WITH = "compras.faltantes"

WAITING = "por_recibir"
UNRESOLVED = "faltantes_sin_res"
RESOLVED = "faltantes_con_res"
PAYMENT_GONE = "Se anuló el pago: para recibir lo que falta tiene que estar pagado o en cuenta corriente."


def _bad(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


# ------------------------------------------------------------------------------------------------------ what is read


def _can_arrive(db: Session, user: Usuario, order: SupplierOrder) -> bool:
    """Paid, or on account. Odoo is always asked, even while the lists wait for it."""
    return order.status == ON_ACCOUNT or (
        order.status == APPROVED and order.id in supplier_order_odoo.paid(db, user, [order], now=True)
    )


def put_on_account(db: Session, order_id: int, user: Usuario) -> SupplierOrder:
    """Also of one that arrived in part and whose payment was undone, so the rest of it can come. While it is paid it
    isn't: it would not be taken back with something received."""
    order = supplier_orders.take(db, order_id)
    if order.status == APPROVED and quantities(db, order, ARRIVAL) and _can_arrive(db, user, order):
        raise HTTPException(status.HTTP_409_CONFLICT, supplier_orders.ALREADY_HERE)
    return supplier_orders.put_on_account(db, order, user.id)


class Step(NamedTuple):
    process: str | None  # the column "Proceso"
    receiving: bool  # some of it arrived, and it is not whole
    payment_unknown: str | None  # why it is not known if it is paid
    arrival_stopped: str | None  # why the rest of it can't be received now


def processes(db: Session, user: Usuario, orders: Iterable[SupplierOrder]) -> dict[int, Step]:
    """Where each one is. Without Odoo, or without a key of one's own there, the orders are still seen, and it says why
    it is not known if they are paid. Call it with nothing pending in `db`: a refused key rolls it back."""
    orders = list(orders)
    approved = [o for o in orders if o.status == APPROVED and o.reception is None]
    begun = set(db.scalars(select(SupplierOrder.id).where(SupplierOrder.id.in_([o.id for o in orders]), _begun())))
    paid: set[int] = set()
    why = None
    if approved:
        try:
            paid = supplier_order_odoo.paid(db, user, approved)
        except HTTPException as error:
            why = error.detail
    unpaid = {o.id for o in approved} - paid

    def _one(order: SupplierOrder) -> Step:
        if order.reception == MISSING:
            return Step(RESOLVED if order.missing_resolved_at else UNRESOLVED, False, None, None)
        if order.reception:
            return Step(order.reception, False, None, None)
        waits = order.status == ON_ACCOUNT or order.id in paid or order.id in begun
        unknown = why if order.id in unpaid else None
        stopped = order.id in begun and order.id in unpaid and not unknown
        gone = PAYMENT_GONE if supplier_order_odoo.is_on() else supplier_order_odoo.OFF
        return Step(WAITING if waits else None, order.id in begun, unknown, gone if stopped else None)

    return {order.id: _one(order) for order in orders}


def _begun() -> Any:
    """The condition of the orders that arrived in part: that is in the warehouse, whatever happens to the payment."""
    line, receipt = SupplierOrderLine, SupplierOrderReceipt
    arrived = select(line.order_id).join(receipt, receipt.line_id == line.id).where(receipt.step == ARRIVAL)
    return and_(SupplierOrder.reception.is_(None), SupplierOrder.id.in_(arrived))


def to_arrive(db: Session, user: Usuario) -> tuple[Any, str | None]:
    """The condition of the orders Depósito waits for: on account, begun or paid. And why the paid ones are not there,
    if there may be some and it is not known."""
    here = or_(SupplierOrder.status == ON_ACCOUNT, _begun())
    maybe = select(SupplierOrder).where(SupplierOrder.status == APPROVED, SupplierOrder.reception.is_(None), ~_begun())
    why = None
    try:
        here = or_(here, SupplierOrder.id.in_(supplier_order_odoo.paid(db, user, db.scalars(maybe).all())))
    except HTTPException as error:
        why = error.detail
    return and_(SupplierOrder.reception.is_(None), here), why


def in_process(process: str) -> Any:
    """The condition of the orders in that step, once they arrived."""
    if process in (UNRESOLVED, RESOLVED):
        resolved = SupplierOrder.missing_resolved_at
        return and_(
            SupplierOrder.reception == MISSING, resolved.is_(None) if process == UNRESOLVED else resolved.is_not(None)
        )
    return SupplierOrder.reception == process


def sizes(db: Session, ids: set[int]) -> dict[int, tuple[int, int]]:
    """Lines and units of each order."""
    line = SupplierOrderLine
    rows = db.execute(
        select(line.order_id, func.count(), func.sum(line.quantity))
        .where(line.order_id.in_(ids))
        .group_by(line.order_id)
    )
    return {order_id: (lines, int(units)) for order_id, lines, units in rows}


def quantities(db: Session, order: SupplierOrder, step: str) -> dict[int, int]:
    """Units of each line that arrived, or that were counted."""
    receipt = SupplierOrderReceipt
    rows = db.execute(
        select(receipt.line_id, func.sum(receipt.quantity))
        .where(receipt.step == step, receipt.line_id.in_([ln.id for ln in order.lines]))
        .group_by(receipt.line_id)
    )
    return {line_id: int(quantity) for line_id, quantity in rows}


class Serials(NamedTuple):
    on: bool  # they are loaded in Pricing
    loaded: int
    products: int
    of_line: dict[int, int]  # the ones each line has; without the lines that need none


def serials(db: Session, order: SupplierOrder) -> Serials | None:
    """The serials of the order; None when they are not loaded here and it has none."""
    one = serial_units.NewOrder(order.id)
    on = serial_loading.takes(db, one)
    loaded, products = serial_units.loaded_in(db, one)
    if not on and not loaded:
        return None
    of_line: dict[int, int] = {}
    if on:
        need = serial_units.which_need(db, {ln.item_id for ln in order.lines})
        have = {units.line.supplier_order_line_id: units.serials for units in serial_units.of_purchase(db, one)}
        of_line = {ln.id: have.get(ln.id, 0) for ln in order.lines if ln.item_id in need}
    return Serials(on, loaded, products, of_line)


def said(order: SupplierOrder) -> tuple[str | None, str | None]:
    """What is missing now, and what was answered about it."""
    if order.reception != MISSING:
        return None, None
    last = {e.kind: e.data for e in reversed(order.events)}
    answer = last.get("faltantes_resuelto", {}).get("text") if order.missing_resolved_at else None
    return last.get("recepcion_con_faltantes", {}).get("missing"), answer


def responsibles(db: Session) -> list[Usuario]:
    """Who can follow the missing units: who manages purchases and sees the new ones."""
    managers = resolver_usuarios_con_algun_permiso(db, permisos_requeridos=[MANAGE])
    see_them = {u.id for u in resolver_usuarios_con_algun_permiso(db, permisos_requeridos=[trial_products.PERMISSION])}
    return [u for u in managers if u.id in see_them]


# --------------------------------------------------------------------------------------------------------- the steps


def _with(db: Session, order: SupplierOrder, step: str, units: list[UnitsIn]) -> dict[int, int]:
    """How many each line would have with these units: never more than what was ordered. It writes nothing."""
    done = quantities(db, order, step)
    lines = {ln.id: ln for ln in order.lines}
    for one in units:
        line = lines.get(one.line_id)
        if line is None:
            raise _bad("Uno de los productos no es de este pedido")
        already = done.get(line.id, 0)
        if one.already is not None and one.already != already:
            raise _conflict(f"{line.name}: la cantidad cambió, ahora hay {already}. Revisala antes de guardar")
        if already + one.quantity > line.quantity:
            raise _conflict(
                f"{line.name}: se pidieron {line.quantity}, ya hay {already} y se quieren sumar {one.quantity}"
            )
        done[line.id] = already + one.quantity
    return done


def _add(db: Session, step: str, units: list[UnitsIn], user_id: int) -> None:
    db.add_all(
        SupplierOrderReceipt(line_id=one.line_id, step=step, quantity=one.quantity, user_id=user_id) for one in units
    )


def _delete(db: Session, order: SupplierOrder, step: str) -> int:
    receipt = SupplierOrderReceipt
    lines = [ln.id for ln in order.lines]
    return db.execute(delete(receipt).where(receipt.step == step, receipt.line_id.in_(lines))).rowcount


def _said(order: SupplierOrder, units: list[UnitsIn]) -> list[dict[str, Any]]:
    codes = {ln.id: ln.code for ln in order.lines}
    return [{"code": codes[one.line_id], "quantity": one.quantity} for one in units]


def _to_arrive(db: Session, order_id: int, user: Usuario) -> SupplierOrder:
    order = supplier_orders.take(db, order_id)
    if order.reception:
        raise _conflict("El pedido ya está recibido")
    if not _can_arrive(db, user, order):
        raise _conflict("Solo se recibe un pedido pagado o en cuenta corriente")
    return order


def arrive_in_part(db: Session, order_id: int, units: list[UnitsIn], user: Usuario) -> SupplierOrder:
    """ "Guardar esta recepción". It never closes the arrival by itself."""
    order = _to_arrive(db, order_id, user)
    _with(db, order, ARRIVAL, units)
    _add(db, ARRIVAL, units, user.id)
    supplier_orders.note(db, order, "recepcion_arribo_parcial", user.id, lines=_said(order, units))
    db.flush()
    return order


def arrive(db: Session, order_id: int, user: Usuario) -> SupplierOrder:
    """ "Marcar pedido como recibido completo". Once it began to arrive in parts, all of them have to be there."""
    order = _to_arrive(db, order_id, user)
    arrived = quantities(db, order, ARRIVAL)
    if arrived and any(arrived.get(ln.id, 0) < ln.quantity for ln in order.lines):
        raise _conflict("Todavía faltan unidades por recibir: guardá lo que llegó hasta cubrir el total")
    order.reception = RECEIVED
    supplier_orders.note(db, order, "recepcion_arribo", user.id)
    db.flush()
    return order


def undo_arrival(db: Session, order_id: int, user_id: int) -> SupplierOrder:
    """Also of an order that arrived in part: if not, one whose rest never comes could not be changed any more."""
    order = supplier_orders.take(db, order_id)
    if order.reception not in (None, RECEIVED) or quantities(db, order, COUNT):
        raise _conflict("Este pedido ya se controló: primero hay que revertir el control")
    arrived = sum(quantities(db, order, ARRIVAL).values())
    if not _delete(db, order, ARRIVAL) and order.reception != RECEIVED:
        raise _conflict("Este pedido no tiene nada recibido para deshacer")
    order.reception = None
    supplier_orders.note(db, order, "recepcion_undo_recibido", user_id, **({"units": arrived} if arrived else {}))
    db.flush()
    return order


def count(db: Session, order_id: int, data: CountIn, user_id: int) -> SupplierOrder:
    """Adds what was counted. With all of it here it is "controlado"; if not, either it goes on later (`keep_open`) or
    somebody says what is missing."""
    order = supplier_orders.take(db, order_id)
    if order.reception not in (RECEIVED, MISSING):
        raise _conflict("Ya está controlado" if order.reception else "Primero hay que marcar el pedido como recibido")
    # That nothing arrived can only be said the first time.
    nothing_arrived = data.missing_text and not data.keep_open and order.reception == RECEIVED
    if not data.lines and not nothing_arrived:
        raise _bad("No hay unidades para guardar")

    counted = _with(db, order, COUNT, data.lines)
    whole = all(counted.get(ln.id, 0) == ln.quantity for ln in order.lines)
    if whole and not data.lines:  # all here, waiting for its serials
        raise _bad("No hay unidades para guardar")
    said: dict[str, Any] = {"lines": _said(order, data.lines)}
    if data.notes:
        said["notes"] = data.notes
    if not whole and not data.keep_open:
        if not data.missing_text:
            raise _bad("Hay que decir qué falta")
        _follow(db, order, data.responsible_id)
        order.reception, order.missing_resolved_at = MISSING, None
        said["missing"] = data.missing_text
        _tell_missing(db, order, data.missing_text)
    _add(db, COUNT, data.lines, user_id)
    db.flush()
    if whole:
        _all_here(db, order)
    kind = "recepcion_con_faltantes" if "missing" in said else "recepcion_registrada"
    supplier_orders.note(db, order, kind, user_id, **said)
    db.flush()
    return order


def _all_here(db: Session, order: SupplierOrder) -> None:
    """Every unit was counted: it is controlled, or still open while some of them has no serial."""
    waits = serial_loading.pending(db, serial_units.NewOrder(order.id))
    order.reception, order.missing_resolved_at = (RECEIVED, None) if waits else (CONTROLLED, order.missing_resolved_at)
    _close_notices(db, order)


def _is_whole(db: Session, order: SupplierOrder) -> bool:
    counted = quantities(db, order, COUNT)
    return all(counted.get(ln.id, 0) == ln.quantity for ln in order.lines)


def settle_serials(db: Session, order_id: int, user_id: int, kind: str = "serials_complete") -> None:
    """After loading or taking out serials, or turning them off: "controlado" is having everything, serials included.
    With units missing it stays as Depósito left it."""
    order = supplier_orders.take(db, order_id)
    before = order.reception
    if before not in (RECEIVED, CONTROLLED) or not _is_whole(db, order):
        return
    _all_here(db, order)
    if order.reception != before:
        supplier_orders.note(db, order, kind if order.reception == CONTROLLED else "serials_missing", user_id)
    db.flush()


def settle_without_serials(db: Session, order_id: int) -> None:
    """They were turned off: an order with everything counted is controlled. One counted by half goes on later, as it can
    without them. Nobody pressed anything, so it goes in the history as of the last one who counted."""
    receipt, line = SupplierOrderReceipt, SupplierOrderLine
    last = (
        select(receipt.user_id)
        .join(line, line.id == receipt.line_id)
        .where(line.order_id == order_id, receipt.step == COUNT)
        .order_by(receipt.id.desc())
        .limit(1)
    )
    settle_serials(db, order_id, db.scalar(last), "serials_turned_off")


def undo_count_with_serials(db: Session, order_id: int, expected: int, user: Usuario) -> SupplierOrder:
    """Undoes the count and takes out every serial of the order, all or nothing. `expected`: how many the person was told.
    One that is or was in a sale can't come out: then nothing is touched, and it says which ones and where."""
    order = supplier_orders.take(db, order_id)
    one = serial_units.NewOrder(order_id)
    loaded, _ = serial_units.loaded_in(db, one)
    if loaded != expected:
        raise _conflict(f"Las series de esta compra cambiaron: ahora son {loaded}. No se tocó nada. Mirala de nuevo.")
    try:
        taken_out = serial_units.take_out_all(db, one, user)
    except serial_units.SerialsRefused as refused:
        raise _conflict(f"{refused}.") from refused
    return _undo_count(db, order, user.id, serials=[{"item_id": u.item_id, "serial": u.serial} for u in taken_out])


def undo_count(db: Session, order_id: int, user_id: int) -> SupplierOrder:
    """ "Revertir control": deletes all that was counted, and it is received again. Not with serials loaded: they would
    be left without units."""
    order = supplier_orders.take(db, order_id)
    loaded, _ = serial_units.loaded_in(db, serial_units.NewOrder(order_id))
    if loaded:
        raise _conflict(
            f"Esta compra tiene {loaded} {'serie cargada' if loaded == 1 else 'series cargadas'}. Para deshacer el "
            "control hay que sacarlas todas juntas: abrí la compra y tocá «Deshacer el control y sacar las series». "
            "Lo puede hacer un administrador, o quien tenga ese permiso."
        )
    return _undo_count(db, order, user_id)


def _undo_count(db: Session, order: SupplierOrder, user_id: int, **more: Any) -> SupplierOrder:
    counted = bool(order.reception) and bool(quantities(db, order, COUNT))
    if order.reception not in (CONTROLLED, MISSING) and not counted:
        raise _conflict("Este pedido no tiene un control para revertir")
    before, deleted = order.reception, _delete(db, order, COUNT)
    order.reception, order.missing_resolved_at = RECEIVED, None
    _close_notices(db, order)
    supplier_orders.note(db, order, "recepcion_undo_control", user_id, before=before, deleted=deleted, **more)
    db.flush()
    return order


def resolve_missing(db: Session, order_id: int, text: str, user: Usuario) -> SupplierOrder:
    """Says what happens with the missing units. They stay missing until somebody counts them."""
    order = supplier_orders.take(db, order_id)
    if user.id != order.responsible_id and not PermisosService(db).tiene_permiso(user, MANAGE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No tenés permiso para resolver faltantes")
    if order.reception != MISSING:
        raise _conflict("Este pedido no tiene faltantes")
    if order.missing_resolved_at:
        raise _conflict("Los faltantes ya fueron resueltos")
    order.missing_resolved_at = datetime.now(UTC)
    supplier_orders.note(db, order, "faltantes_resuelto", user.id, text=text)
    _close_notices(db, order)
    _tell_resolved(db, order, text)
    db.flush()
    return order


# ------------------------------------------------------------------------------------------------- who is told of it


def _follow(db: Session, order: SupplierOrder, responsible_id: int | None) -> None:
    if responsible_id is None or responsible_id == (order.responsible_id or order.created_by_id):
        return
    if responsible_id not in {u.id for u in responsibles(db)}:
        raise _bad("Esa persona no puede seguir los faltantes")
    order.responsible_id = responsible_id


def _notice(
    user_id: int, order: SupplierOrder, kind: str, message: str, severity: SeveridadNotificacion
) -> Notificacion:
    return Notificacion(user_id=user_id, tipo=kind, item_id=order.id, mensaje=message, severidad=severity)


def _tell_missing(db: Session, order: SupplierOrder, text: str) -> None:
    user_id = order.responsible_id or order.created_by_id
    if not esta_silenciada(db, user_id, MUTED_WITH):
        message = f"Faltantes en {order.number} ({order.supplier.name}): {text}"
        db.add(_notice(user_id, order, NOTICE, message, SeveridadNotificacion.WARNING))


def _tell_resolved(db: Session, order: SupplierOrder, text: str) -> None:
    """Depósito, but only who sees the new purchases: until the migration they are test ones."""
    see_them = {u.id for u in resolver_usuarios_con_algun_permiso(db, permisos_requeridos=[trial_products.PERMISSION])}
    message = f"Faltantes resueltos en {order.number} ({order.supplier.name}): {text}"
    for user in resolver_usuarios_con_algun_permiso(db, permisos_requeridos=[RECEIVE]):
        if user.id in see_them and not esta_silenciada(db, user.id, f"{MUTED_WITH}_resuelto"):
            db.add(_notice(user.id, order, NOTICE_RESOLVED, message, SeveridadNotificacion.INFO))


def _close_notices(db: Session, order: SupplierOrder) -> None:
    db.execute(
        update(Notificacion)
        .where(
            Notificacion.tipo == NOTICE,
            Notificacion.item_id == order.id,
            Notificacion.estado != EstadoNotificacion.DESCARTADA,
        )
        .values(estado=EstadoNotificacion.DESCARTADA, fecha_descarte=datetime.now(UTC), leida=True)
    )
