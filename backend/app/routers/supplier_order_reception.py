"""Depósito and the trash of the orders made in Pricing (odoo-roadmap N, PR 4). The rules are in
`supplier_order_reception` and `supplier_order_trash`."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.supplier_order import ARRIVAL, COUNT, SupplierOrder, SupplierOrderTrash
from app.models.trial_product import TrialProduct
from app.models.usuario import Usuario
from app.routers.supplier_orders import detail
from app.schemas.supplier_order import (
    ArrivalIn,
    CountIn,
    Named,
    OrderId,
    ReceptionLine,
    ReceptionOut,
    ResolveIn,
    SerialsOut,
    TrashDetail,
    TrashOut,
    TrashPage,
    UndoWithSerials,
    WithReason,
)
from app.services import supplier_order_attachments, supplier_orders, trial_products
from app.services import supplier_order_reception as reception
from app.services import supplier_order_trash as trash

router = APIRouter(
    prefix="/administracion/compras-nuevas", dependencies=[Depends(require_permiso(trial_products.PERMISSION))]
)
_receive = require_permiso(reception.RECEIVE)
_undo_with_serials = require_permiso(reception.UNDO_WITH_SERIALS)
_delete = require_permiso(trash.PERMISSION)
ORDER = "/pedidos/{order_id}/recepcion"


def _name(user: Usuario) -> str:
    return user.nombre or user.username


def _out(db: Session, user: Usuario, order: SupplierOrder) -> ReceptionOut:
    step = reception.processes(db, user, [order])[order.id]
    warehouses = supplier_orders.warehouse_names(db, {ln.warehouse_id for ln in order.lines})
    items = {ln.item_id for ln in order.lines}
    eans = dict(db.execute(select(TrialProduct.item_id, TrialProduct.ean).where(TrialProduct.item_id.in_(items))).all())
    missing, answer = reception.said(order)
    arrived, counted = (reception.quantities(db, order, step) for step in (ARRIVAL, COUNT))
    serials = reception.serials(db, order)
    return ReceptionOut(
        order_id=order.id,
        number=order.number,
        status=order.status,
        reception=order.reception,
        process=step.process,
        arrival_stopped=step.arrival_stopped,
        needs_pickup=order.needs_pickup,
        responsible_id=order.responsible_id or order.created_by_id,
        missing_text=missing,
        resolution=answer,
        serials=serials and SerialsOut(on=serials.on, loaded=serials.loaded, products=serials.products),
        lines=[
            ReceptionLine(
                line_id=ln.id,
                code=ln.code,
                name=ln.name,
                ean=eans[ln.item_id],
                warehouse_name=warehouses.get(ln.warehouse_id),
                ordered=ln.quantity,
                arrived=arrived.get(ln.id, 0),
                counted=counted.get(ln.id, 0),
                serials=serials.of_line.get(ln.id) if serials else None,
            )
            for ln in order.lines
        ],
    )


def _saved(db: Session, user: Usuario, order: SupplierOrder) -> ReceptionOut:
    db.commit()
    db.expire(order)  # its history as it was saved
    return _out(db, user, order)


@router.get("/pedidos/responsables", response_model=list[Named])
def list_responsibles(db: Session = Depends(get_db), _user: Usuario = Depends(_receive)) -> list[Named]:
    """Who can follow the missing units."""
    return [Named(id=u.id, name=_name(u)) for u in reception.responsibles(db)]


@router.get(ORDER, response_model=ReceptionOut)
def get_reception(order_id: OrderId, db: Session = Depends(get_db), user: Usuario = Depends(_receive)) -> ReceptionOut:
    """Each product of the order, with what arrived and what was counted. No costs."""
    return _out(db, user, supplier_orders.read(db, order_id))


@router.post(f"{ORDER}/arribos", response_model=ReceptionOut)
def arrive_in_part(
    order_id: OrderId, data: ArrivalIn, db: Session = Depends(get_db), user: Usuario = Depends(_receive)
) -> ReceptionOut:
    """Saves the units that came now. The rest can come later."""
    return _saved(db, user, reception.arrive_in_part(db, order_id, data.lines, user))


@router.post(f"{ORDER}/recibido", response_model=ReceptionOut)
def arrive(order_id: OrderId, db: Session = Depends(get_db), user: Usuario = Depends(_receive)) -> ReceptionOut:
    """All of it is here. It still has to be counted."""
    return _saved(db, user, reception.arrive(db, order_id, user))


@router.post(f"{ORDER}/deshacer-recibido", response_model=ReceptionOut)
def undo_arrival(order_id: OrderId, db: Session = Depends(get_db), user: Usuario = Depends(_receive)) -> ReceptionOut:
    """Waiting to be received again, with nothing arrived."""
    return _saved(db, user, reception.undo_arrival(db, order_id, user.id))


@router.post(f"{ORDER}/conteos", response_model=ReceptionOut)
def count(
    order_id: OrderId, data: CountIn, db: Session = Depends(get_db), user: Usuario = Depends(_receive)
) -> ReceptionOut:
    """Adds counted units: it ends controlled, with units missing, or goes on later."""
    return _saved(db, user, reception.count(db, order_id, data, user.id))


@router.post(f"{ORDER}/revertir-control", response_model=ReceptionOut)
def undo_count(order_id: OrderId, db: Session = Depends(get_db), user: Usuario = Depends(_receive)) -> ReceptionOut:
    """Deletes the whole count of the order."""
    return _saved(db, user, reception.undo_count(db, order_id, user.id))


@router.post(f"{ORDER}/undo-control-with-serials", response_model=ReceptionOut)
def undo_count_with_serials(
    order_id: OrderId,
    data: UndoWithSerials,
    db: Session = Depends(get_db),
    user: Usuario = Depends(_undo_with_serials),
) -> ReceptionOut:
    """Deletes the whole count of the order and takes out its serials, all of them or none."""
    return _saved(db, user, reception.undo_count_with_serials(db, order_id, data.serials, user))


@router.post(f"{ORDER}/resolver-faltantes", response_model=ReceptionOut)
def resolve_missing(
    order_id: OrderId, data: ResolveIn, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> ReceptionOut:
    """Says what happens with the missing units. For who manages purchases, or follows these."""
    return _saved(db, user, reception.resolve_missing(db, order_id, data.text, user))


# ---------------------------------------------------------------------------------------------------------- the trash


def _kept(kept: SupplierOrderTrash) -> dict:
    same = ("id", "number", "status", "reason", "created_at")
    return {
        **{name: getattr(kept, name) for name in same},
        **{name: kept.snapshot[name] for name in ("supplier_name", "company_name", "currency", "total")},
        "deleted_by_name": _name(kept.deleted_by),
    }


@router.delete("/pedidos/{order_id}", response_model=TrashOut)
def delete_order(
    order_id: OrderId, data: WithReason, db: Session = Depends(get_db), user: Usuario = Depends(_delete)
) -> TrashOut:
    """Deletes for good a draft, or an old cancelled one that was never approved. What it was stays in the trash."""
    order = supplier_orders.take(db, order_id)
    kept, files = trash.delete(db, order, detail(db, user, order).model_dump(mode="json"), data.reason, user.id)
    db.commit()
    for path in files:
        supplier_order_attachments.remove_from_disk(path)
    return TrashOut(**_kept(kept))


@router.get("/papelera", response_model=TrashPage)
def list_trash(
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: Usuario = Depends(_delete),
) -> TrashPage:
    """The deleted orders, the last one first."""
    rows, total = trash.search(db, page, page_size)
    return TrashPage(items=[TrashOut(**_kept(one)) for one in rows], total=total)


@router.get("/papelera/{trash_id}", response_model=TrashDetail)
def get_trash(trash_id: OrderId, db: Session = Depends(get_db), _user: Usuario = Depends(_delete)) -> TrashDetail:
    """A deleted order, as it was."""
    kept = trash.read(db, trash_id)
    return TrashDetail(**_kept(kept), snapshot=kept.snapshot)
