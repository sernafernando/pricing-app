"""The supplier's invoice and the payments of the purchases made in Pricing, over Odoo (odoo-roadmap N).

The same permissions as today's Compras: whoever manages the orders enters the invoice, and only who pays can pay.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.supplier_order import OrderId
from app.schemas.supplier_order_money import BillIn, BillUndo, OrderMoney, PaymentIn, PaymentUndo, Source
from app.services import supplier_order_odoo, supplier_orders, trial_products

router = APIRouter(
    prefix="/administracion/compras-nuevas",
    dependencies=[Depends(require_permiso(trial_products.PERMISSION))],
)
_see = require_permiso("administracion.ver_ordenes_compra")
_manage = require_permiso("administracion.gestionar_ordenes_compra")
_pay = require_permiso("administracion.ejecutar_pagos")


def _saved(db: Session, money: OrderMoney) -> OrderMoney:
    db.commit()
    return money


@router.get("/fuentes-de-fondos", response_model=list[Source])
def list_sources(db: Session = Depends(get_db), user: Usuario = Depends(_pay)) -> list[Source]:
    """The cajas and banks of Odoo it can be paid from, with their balance."""
    return supplier_order_odoo.sources(db, user)


@router.get("/pedidos/{order_id}/odoo", response_model=OrderMoney)
def get_money(order_id: OrderId, db: Session = Depends(get_db), user: Usuario = Depends(_see)) -> OrderMoney:
    """How the order is in Odoo: its invoice, its payments and what is owed."""
    return supplier_order_odoo.read(db, supplier_orders.read(db, order_id), user)


@router.post("/pedidos/{order_id}/odoo", response_model=OrderMoney)
def send_to_odoo(order_id: OrderId, db: Session = Depends(get_db), user: Usuario = Depends(_manage)) -> OrderMoney:
    """Sends an approved one that didn't get there."""
    return _saved(db, supplier_order_odoo.send(db, order_id, user))


@router.post("/pedidos/{order_id}/factura", response_model=OrderMoney)
def enter_bill(
    order_id: OrderId, data: BillIn, db: Session = Depends(get_db), user: Usuario = Depends(_manage)
) -> OrderMoney:
    """Enters the supplier's invoice, for the whole order."""
    return _saved(db, supplier_order_odoo.bill(db, order_id, data.number, data.date.isoformat(), user))


@router.post("/pedidos/{order_id}/factura/anular", response_model=OrderMoney)
def undo_bill(
    order_id: OrderId, data: BillUndo, db: Session = Depends(get_db), user: Usuario = Depends(_manage)
) -> OrderMoney:
    """Cancels the invoice. What was paid stays paid."""
    return _saved(db, supplier_order_odoo.undo_bill(db, order_id, data.number, data.reason, user))


@router.post("/pedidos/{order_id}/pagos", response_model=OrderMoney)
def pay_order(
    order_id: OrderId, data: PaymentIn, db: Session = Depends(get_db), user: Usuario = Depends(_pay)
) -> OrderMoney:
    """Pays all or part of what is owed."""
    money = supplier_order_odoo.pay(
        db,
        order_id,
        position=data.position,
        source_id=data.source_id,
        amount=data.amount,
        day=data.date.isoformat(),
        user=user,
    )
    return _saved(db, money)


@router.post("/pedidos/{order_id}/pagos/{position}/anular", response_model=OrderMoney)
def undo_payment(
    order_id: OrderId,
    position: Annotated[int, Path(ge=1, le=1000)],
    data: PaymentUndo,
    db: Session = Depends(get_db),
    user: Usuario = Depends(_pay),
) -> OrderMoney:
    """Cancels a payment, and the money goes back to where it left from."""
    return _saved(db, supplier_order_odoo.undo_payment(db, order_id, position, data.reason, user))
