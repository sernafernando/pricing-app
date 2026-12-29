"""A purchase order made in Pricing, in Odoo: its supplier's invoice and its payments (odoo-roadmap N).

Pricing decides who may do what and writes the history; the money lives only in Odoo, so nothing of it is kept here. The
addon `pricing_bridge_purchases` does each thing once: every call can be repeated, and a payment says which one of its
order it is (the 1st, the 2nd...).

Each thing is done in Odoo by the person who does it here, with their own key (owner, 09/12): without one it is not done,
and they are told. There is no other key to fall back on, and nothing here runs without a person.

Off until `ODOO_PURCHASES_ON`: then the orders work as they did, without Odoo.

Every change takes the order's row first, so it can't be cancelled while it is paid. The caller commits.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from decimal import Decimal
from time import monotonic
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.secretos import SecretosNoConfigurados
from app.models.supplier_order import APPROVED, SupplierOrder, SupplierOrderEvent
from app.models.usuario import Usuario
from app.schemas.supplier_order_money import OrderMoney, Source
from app.services import supplier_orders
from app.services.odoo.credenciales import OdooSinAcceso, ejecutar, renovar_clave
from app.services.odoo.rpc import (
    OdooCredencialesInvalidas,
    OdooError,
    OdooNoConfigurado,
    OdooNoResponde,
    OdooPermiso,
    OdooValidacion,
)

logger = logging.getLogger(__name__)

LOST, NOT_SENT, SENT, BILLED, BILL_UNDONE, PAID, PAYMENT_UNDONE = (
    "sin_respuesta_de_odoo",
    "no_enviado_a_odoo",
    "enviado_a_odoo",
    "factura_cargada",
    "factura_anulada",
    "pagado",
    "pago_anulado",
)
# Both can be billed and paid. "Cuenta corriente" (approved, to be paid later) comes with the reception.
PAYABLE = (APPROVED, "en_cuenta_corriente")
SECONDS = 30.0  # confirming an order also makes its reception
READ_SECONDS = 5.0  # a list waits for it
ASLEEP_SECONDS = 30.0  # after Odoo failed to answer, lists say so at once instead of waiting for it again
_asleep_until = 0.0  # in this process
_refused_until: dict[int, float] = {}  # the same for who has a key that Odoo refused and could not be renewed
OFF = "La conexión de compras con Odoo no está configurada."
NO_ANSWER = "Odoo no contestó y no se sabe si quedó hecho. Actualizá la página antes de repetirlo."
UNREAD = "No se pudo leer Odoo. Probá de nuevo en un rato."
OFF_BUT_SENT = "La compra ya se mandó a Odoo y la conexión está apagada: no se puede cancelar ni corregir."
NO_KEY = "No tenés una clave de Odoo activa. Pedile a sistemas que te la habilite: en Odoo todo se hace a tu nombre."
KEY_RENEWED = "Odoo rechazó tu clave y ya se generó una nueva. Probá de nuevo."
KEY_REFUSED = "Odoo rechazó tu clave y no se pudo renovar. Avisale a sistemas."
NO_PERMISSION = "Tu usuario de Odoo todavía no tiene habilitadas las compras. Avisale a sistemas."
FAILED = "Odoo no pudo hacerlo. Probá de nuevo en un rato."
DOLLARS = "Las compras en dólares todavía no se mandan a Odoo."


class _NoAnswer(HTTPException):
    """It may have been done or not."""


def is_on() -> bool:
    return settings.ODOO_PURCHASES_ON


def _unavailable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail)


def _call(db: Session, user: Usuario, method: str, *args: Any, seconds: float = SECONDS) -> Any:
    """As `user`, with their own key and no other. Only Odoo's own validation text reaches the person."""
    global _asleep_until
    if not is_on():
        raise _unavailable(OFF)
    try:
        try:
            answer = ejecutar(db, user, "purchase.order", method, args, timeout=seconds)
            _asleep_until = 0.0
        except (OdooCredencialesInvalidas, OdooPermiso, OdooValidacion):
            _asleep_until = 0.0  # a refusal is an answer too
            raise
    except OdooSinAcceso as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NO_KEY) from error
    except OdooCredencialesInvalidas as error:
        db.rollback()  # what this step had changed: a new key is saved now, and nothing else
        if renovar_clave(db, user):
            _refused_until.pop(user.id, None)
            raise _unavailable(KEY_RENEWED) from error
        _refused_until[user.id] = monotonic() + ASLEEP_SECONDS
        raise _unavailable(KEY_REFUSED) from error
    except OdooValidacion as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.mensaje_odoo) from error
    except OdooNoResponde as error:
        raise _NoAnswer(status.HTTP_503_SERVICE_UNAVAILABLE, NO_ANSWER) from error
    except OdooPermiso as error:
        raise _unavailable(NO_PERMISSION) from error
    except (OdooNoConfigurado, SecretosNoConfigurados) as error:
        raise _unavailable(OFF) from error
    except OdooError as error:
        raise _unavailable(FAILED) from error
    _refused_until.pop(user.id, None)
    return answer


def _ask(db: Session, user: Usuario, method: str, *args: Any) -> Any:
    """A call that changes nothing: without an answer there is nothing that may have been done. Only these
    put the lists to wait: one slow order being made does not mean Odoo is not answering."""
    global _asleep_until
    try:
        return _call(db, user, method, *args, seconds=READ_SECONDS)
    except _NoAnswer as error:
        _asleep_until = monotonic() + ASLEEP_SECONDS
        raise _unavailable(UNREAD) from error


def _take(db: Session, order_id: int) -> SupplierOrder:
    order = supplier_orders.take(db, order_id)
    if order.status not in PAYABLE:
        raise HTTPException(status.HTTP_409_CONFLICT, f"El pedido está en estado '{order.status}' y no aprobado")
    if order.currency != "ARS":
        raise HTTPException(status.HTTP_409_CONFLICT, DOLLARS)
    return order


def _note(db: Session, order: SupplierOrder, kind: str, user: Usuario, **data: Any) -> None:
    """Once: a repeated call, that did nothing new in Odoo, is not written again. `data` starts with what it is about."""
    about = next(iter(data))
    last = db.scalar(
        select(SupplierOrderEvent.kind)
        .where(
            SupplierOrderEvent.order_id == order.id,
            SupplierOrderEvent.kind.in_((SENT, BILLED, BILL_UNDONE, PAID, PAYMENT_UNDONE)),
            SupplierOrderEvent.data[about].astext == str(data[about]),
        )
        .order_by(SupplierOrderEvent.id.desc())
        .limit(1)
    )
    if last != kind:
        supplier_orders.note(db, order, kind, user.id, **data)
        db.flush()


def _do(db: Session, order: SupplierOrder, user: Usuario, kind: str, method: str, *args: Any, **about: Any) -> Any:
    """A call that changes something. If its answer is lost, the history says who tried what: once the page is read
    again it may be done, and nobody would repeat it. That note is saved here, as the call ends in an error."""
    try:
        return _call(db, user, method, order.number, *args)
    except _NoAnswer:
        supplier_orders.note(db, order, LOST, user.id, tried=kind, **about)
        db.commit()
        raise


def _content(order: SupplierOrder) -> tuple[str, dict[str, Any]]:
    """What Odoo needs of it, and its fingerprint: the same order always gives the same one."""
    content = {
        "supplier_id": order.supplier_id,
        "currency": order.currency,
        "total": str(order.total),
        "lines": [
            {
                "item_id": ln.item_id,
                "name": f"[{ln.code}] {ln.name}",
                "quantity": ln.quantity,
                "unit_cost": str(ln.unit_cost),
                "discount": str(ln.discount),
                "vat": str(ln.vat_rate),
            }
            for ln in order.lines
        ],
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest(), content


def _money(state: dict[str, Any]) -> OrderMoney:
    return OrderMoney(status="cancelled" if state["state"] == "cancel" else "present", **state)


def send(db: Session, order_id: int, user: Usuario) -> OrderMoney:
    """Makes it in Odoo, or finds it if it is there."""
    order = _take(db, order_id)
    state = _do(db, order, user, SENT, "pricing_send", *_content(order))
    _note(db, order, SENT, user, name=state["name"])
    return _money(state)


def send_if_on(db: Session, order: SupplierOrder, user: Usuario) -> None:
    """Right after the approval was saved. If it can't be, the order stays approved, its history says why, and anybody
    who may can send it from its screen. Commits."""
    if not is_on() or order.status not in PAYABLE or order.currency != "ARS":
        return
    order_id = order.id
    try:
        send(db, order_id, user)
        db.commit()
    except HTTPException as error:
        db.rollback()
        logger.warning("Supplier order %s approved but not in Odoo: %s", order_id, error.detail)
        if not isinstance(error, _NoAnswer):  # that one is written down already
            supplier_orders.note(db, order, NOT_SENT, user.id, reason=error.detail)
            db.commit()


def cancel_if_sent(db: Session, order: SupplierOrder, user: Usuario) -> None:
    """Before its cancellation is saved: if Odoo refuses, because it has an invoice or a payment, nothing changes here.
    One that never got there is refused by Odoo if it arrives later. With the connection turned off afterwards, one that
    may be in Odoo can't be cancelled: it would stay alive there."""
    if order.approved_by_id is None or order.currency != "ARS":
        return
    if is_on():
        _call(db, user, "pricing_cancel", order.number)
    elif any(event.kind in (SENT, LOST) for event in order.events):
        raise _unavailable(OFF_BUT_SENT)


def read(db: Session, order: SupplierOrder, user: Usuario) -> OrderMoney:
    if not is_on():
        return OrderMoney(status="off")
    if order.currency != "ARS":
        return OrderMoney(status="dollars")
    state = _ask(db, user, "pricing_read", [order.number]).get(order.number)
    return _money(state) if state else OrderMoney(status="absent")


def paid(db: Session, user: Usuario, orders: Iterable[SupplierOrder], *, now: bool = False) -> set[int]:
    """The ids of those with nothing left to pay, asking Odoo once for all of them. If it can't be known, an
    error with the reason for the person (503; 403 if `user` has no key), never an empty set. Empty with the connection
    off: nothing can have been paid.

    A list does not ask again for a while after Odoo did not answer, or refused this person's key. `now`: a step of the
    person that depends on it, that always asks."""
    ids = {order.number: order.id for order in orders if order.status in PAYABLE and order.currency == "ARS"}
    if not ids or not is_on():
        return set()
    if not now and monotonic() < _asleep_until:
        raise _unavailable(UNREAD)
    if not now and monotonic() < _refused_until.get(user.id, 0.0):
        raise _unavailable(KEY_REFUSED)
    return {ids[number] for number, state in _ask(db, user, "pricing_read", list(ids)).items() if _money(state).paid}


def sources(db: Session, user: Usuario) -> list[Source]:
    """The cajas and banks it can be paid from."""
    return [Source(**row) for row in _ask(db, user, "pricing_sources")]


def bill(db: Session, order_id: int, number: str, day: str, user: Usuario) -> OrderMoney:
    order = _take(db, order_id)
    state = _do(db, order, user, BILLED, "pricing_bill", number, day, number=number, date=day)
    _note(db, order, BILLED, user, number=number, date=day)
    return _money(state)


def undo_bill(db: Session, order_id: int, number: str, reason: str, user: Usuario) -> OrderMoney:
    order = _take(db, order_id)
    state = _do(db, order, user, BILL_UNDONE, "pricing_undo_bill", number, number=number, reason=reason)
    _note(db, order, BILL_UNDONE, user, number=number, reason=reason)
    return _money(state)


def pay(
    db: Session, order_id: int, *, position: int, source_id: int, amount: Decimal, day: str, user: Usuario
) -> OrderMoney:
    order = _take(db, order_id)
    about = {"position": position, "amount": str(amount), "date": day}
    money = _money(_do(db, order, user, PAID, "pricing_pay", position, source_id, str(amount), day, **about))
    source = next(p.source for p in money.payments if p.position == position)
    _note(db, order, PAID, user, **about, source=source)
    return money


def undo_payment(db: Session, order_id: int, position: int, reason: str, user: Usuario) -> OrderMoney:
    order = _take(db, order_id)
    about = {"position": position, "reason": reason}
    money = _money(_do(db, order, user, PAYMENT_UNDONE, "pricing_undo_payment", position, **about))
    amount = next(str(p.amount) for p in money.payments if p.position == position)
    _note(db, order, PAYMENT_UNDONE, user, **about, amount=amount)
    return money
