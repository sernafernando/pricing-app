"""Purchase orders made in Pricing (odoo-roadmap N), apart from today's Compras.

Each action asks for the same permission as today's, plus the one of the trial products: until the migration there are
only test purchases.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.supplier_order import SupplierOrder
from app.models.usuario import Usuario
from app.schemas.supplier_order import (
    EventOut,
    LineOut,
    Named,
    Options,
    OrderApprove,
    OrderCancel,
    OrderCorrect,
    OrderCreate,
    OrderDetail,
    OrderPage,
    OrderReject,
    OrderSummary,
    OrderUpdate,
    ProductOut,
    RateChange,
    Status,
    Text,
    VatOut,
)
from app.services import supplier_order_odoo, supplier_orders, trial_products

router = APIRouter(
    prefix="/administracion/compras-nuevas/pedidos",
    dependencies=[Depends(require_permiso(trial_products.PERMISSION))],
)
_see = require_permiso("administracion.ver_ordenes_compra")
_manage = require_permiso("administracion.gestionar_ordenes_compra")
_approve = require_permiso("administracion.aprobar_ordenes_compra")
_set_rate = require_permiso("administracion.ajustar_cc_proveedor_manual")
Typed = Annotated[Text | None, Query(max_length=100)]
Day = Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2999, 12, 31))]


def _name(user: Usuario | None) -> str | None:
    return (user.nombre or user.username) if user else None


def _summary(order: SupplierOrder) -> dict:
    same = ("id", "number", "status", "company_id", "supplier_id", "currency", "exchange_rate", "total")
    same += ("payment_terms", "payment_date", "created_at")
    return {
        **{name: getattr(order, name) for name in same},
        "company_name": order.company.nombre,
        "supplier_name": order.supplier.name,
        "created_by_name": _name(order.created_by),
    }


def _detail(db: Session, order: SupplierOrder) -> OrderDetail:
    warehouses = supplier_orders.warehouse_names(db, {ln.warehouse_id for ln in order.lines})
    same = ("net", "vat", "needs_pickup", "invoice_number", "invoice_documents", "order_documents", "notes")
    of_line = ("id", "item_id", "code", "name", "warehouse_id", "quantity", "unit_cost", "discount", "vat_rate", "net")
    old, new = order.corrects, order.corrected_by
    return OrderDetail(
        **_summary(order),
        **{name: getattr(order, name) for name in same},
        company_legal_name=order.company.razon_social,
        company_tax_id=order.company.cuit,
        company_address=order.company.direccion,
        vat_by_rate=[VatOut(rate=rate, amount=amount) for rate, amount in supplier_orders.vat_by_rate(order.lines)],
        approved_by_name=_name(order.approved_by),
        corrects_id=old and old.id,
        corrects_number=old and old.number,
        corrected_by_id=new and new.id,
        corrected_by_number=new and new.number,
        lines=[
            LineOut(**{name: getattr(ln, name) for name in of_line}, warehouse_name=warehouses.get(ln.warehouse_id))
            for ln in order.lines
        ],
        events=[
            EventOut(id=e.id, kind=e.kind, user_name=_name(e.user), data=e.data, created_at=e.created_at)
            for e in order.events
        ],
    )


def _saved(db: Session, order: SupplierOrder) -> OrderDetail:
    db.commit()
    db.expire(order)  # its lines and history as they were saved
    return _detail(db, order)


def _approved(db: Session, order: SupplierOrder, user: Usuario) -> OrderDetail:
    db.commit()
    supplier_order_odoo.send_if_on(db, order, user)
    return _saved(db, order)


@router.get("", response_model=OrderPage)
def list_orders(
    state: Status | None = Query(None, alias="status"),
    exclude_status: Status | None = None,
    company_id: int | None = None,
    supplier_id: int | None = None,
    created_by_id: int | None = None,
    date_from: Day = None,
    date_to: Day = None,
    number: Typed = None,
    product: Typed = None,
    invoice: Typed = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(_see),
) -> OrderPage:
    """The orders, the newest first."""
    rows, total = supplier_orders.search(
        db,
        state=state,
        exclude=exclude_status,
        company_id=company_id,
        supplier_id=supplier_id,
        created_by_id=created_by_id,
        date_from=date_from,
        date_to=date_to,
        number=number,
        product=product,
        invoice=invoice,
        page=page,
        page_size=page_size,
    )
    return OrderPage(items=[OrderSummary(**_summary(o)) for o in rows], total=total)


@router.get("/opciones", response_model=Options)
def get_options(db: Session = Depends(get_db), _user: Usuario = Depends(_see)) -> Options:
    """What the form and the filters offer."""
    found = supplier_orders.options(db)
    return Options(**{name: [Named(id=i, name=text) for i, text in rows] for name, rows in found.items()})


@router.get("/productos", response_model=list[ProductOut])
def search_products(
    q: Annotated[Text, Query(max_length=100)], db: Session = Depends(get_db), _user: Usuario = Depends(_manage)
) -> list[ProductOut]:
    """The products that can be ordered, by name, code or EAN."""
    return [
        ProductOut(item_id=p.item_id, code=p.code, name=p.name, vat_rate=p.vat)
        for p in trial_products.search(db, q, 20)
    ]


@router.get("/{order_id}", response_model=OrderDetail)
def get_order(order_id: int, db: Session = Depends(get_db), _user: Usuario = Depends(_see)) -> OrderDetail:
    """One order with its lines and its history. It is also what "Imprimir" prints."""
    return _detail(db, supplier_orders.read(db, order_id))


@router.post("", response_model=OrderDetail, status_code=status.HTTP_201_CREATED)
def create_order(data: OrderCreate, db: Session = Depends(get_db), user: Usuario = Depends(_manage)) -> OrderDetail:
    """Makes a draft. The total is worked out from its lines."""
    return _saved(db, supplier_orders.create(db, data, user.id))


@router.put("/{order_id}", response_model=OrderDetail)
def edit_order(
    order_id: int, data: OrderUpdate, db: Session = Depends(get_db), user: Usuario = Depends(_manage)
) -> OrderDetail:
    """Changes what is sent: anything in a draft, only the papers in an approved one."""
    return _saved(db, supplier_orders.edit(db, order_id, data, user.id))


@router.put("/{order_id}/tipo-cambio", response_model=OrderDetail)
def set_order_rate(
    order_id: int, data: RateChange, db: Session = Depends(get_db), user: Usuario = Depends(_set_rate)
) -> OrderDetail:
    """Sets the exchange rate of an approved order in dollars, with a reason."""
    return _saved(db, supplier_orders.set_rate(db, order_id, data.exchange_rate, data.reason, user.id))


@router.post("/{order_id}/enviar-aprobacion", response_model=OrderDetail)
def send_order(order_id: int, db: Session = Depends(get_db), user: Usuario = Depends(_manage)) -> OrderDetail:
    """Draft to waiting for approval."""
    return _saved(db, supplier_orders.move(db, order_id, "send", user.id))


@router.post("/{order_id}/aprobar", response_model=OrderDetail)
def approve_order(
    order_id: int,
    data: OrderApprove = Body(default_factory=OrderApprove),
    db: Session = Depends(get_db),
    user: Usuario = Depends(_approve),
) -> OrderDetail:
    """Approves it, and optionally sets the day it is expected to be paid. Then it goes to Odoo, if it is connected."""
    return _approved(db, supplier_orders.move(db, order_id, "approve", user.id, payment_date=data.payment_date), user)


@router.post("/{order_id}/rechazar", response_model=OrderDetail)
def reject_order(
    order_id: int, data: OrderReject, db: Session = Depends(get_db), user: Usuario = Depends(_approve)
) -> OrderDetail:
    """Sends it back to be changed, or cancels it for good. Always with a reason."""
    step = "send_back" if data.action == "devolver_a_borrador" else "reject"
    return _saved(db, supplier_orders.move(db, order_id, step, user.id, reason=data.reason))


@router.post("/{order_id}/reabrir", response_model=OrderDetail)
def reopen_order(order_id: int, db: Session = Depends(get_db), user: Usuario = Depends(_manage)) -> OrderDetail:
    """A rejected one, back to draft."""
    return _saved(db, supplier_orders.move(db, order_id, "reopen", user.id))


@router.post("/{order_id}/cancelar", response_model=OrderDetail)
def cancel_order(
    order_id: int,
    data: OrderCancel = Body(default_factory=OrderCancel),
    db: Session = Depends(get_db),
    user: Usuario = Depends(_manage),
) -> OrderDetail:
    """Cancels a draft, a rejected one or an approved one (this one with a reason)."""
    order = supplier_orders.cancel(db, order_id, data.reason, user.id)
    supplier_order_odoo.cancel_if_sent(db, order, user)
    return _saved(db, order)


@router.post("/{order_id}/corregir", response_model=OrderDetail, status_code=status.HTTP_201_CREATED)
def correct_order(
    order_id: int, data: OrderCorrect, db: Session = Depends(get_db), user: Usuario = Depends(_manage)
) -> OrderDetail:
    """Cancels an approved order and answers the one that takes its place."""
    order = supplier_orders.correct(db, order_id, data, user.id)
    supplier_order_odoo.cancel_if_sent(db, order.corrects, user)
    return _approved(db, order, user)
