"""Deleting for good an order made in Pricing, with today's rules: a draft, or one cancelled some time ago, that was
never approved. What it was stays in the trash, and can't be brought back. The caller commits, and then deletes from
disk the files that `delete` answers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy import delete as sql_delete
from sqlalchemy.orm import Session, joinedload

from app.models.configuracion import Configuracion
from app.models.supplier_order import CANCELLED, DRAFT, SupplierOrder, SupplierOrderTrash
from app.services import supplier_order_attachments as attachments

PERMISSION = "administracion.eliminar_compras_basura"
# The same setting as today's.
DAYS_SETTING, DAYS = "compras.dias_retencion_cancelados", 30


def days_to_wait(db: Session) -> int:
    value = db.scalar(select(Configuracion.valor).where(Configuracion.clave == DAYS_SETTING))
    try:
        return max(0, int(str(value).strip()))
    except ValueError:
        return DAYS


def why_not(order: SupplierOrder, days: int) -> str | None:
    """Why it can't be deleted, or None."""
    if order.status not in (DRAFT, CANCELLED):
        return "Solo se eliminan pedidos en borrador o cancelados"
    if order.approved_by_id is not None:
        return "El pedido estuvo aprobado: no se puede eliminar"
    if order.status == CANCELLED and order.updated_at > datetime.now(UTC) - timedelta(days=days):
        return f"El pedido se canceló hace menos de {days} días: hay que esperar para eliminarlo"
    return None


def delete(
    db: Session, order: SupplierOrder, snapshot: dict[str, Any], reason: str, user_id: int
) -> tuple[SupplierOrderTrash, list[Path]]:
    """`order` comes with its turn taken."""
    refused = why_not(order, days_to_wait(db))
    if refused:
        raise HTTPException(status.HTTP_409_CONFLICT, refused)
    files = attachments.of_order(db, order.id)
    kept = SupplierOrderTrash(
        number=order.number,
        status=order.status,
        reason=reason,
        snapshot={**snapshot, "attachments": [one.name for one in files]},
        deleted_by_id=user_id,
    )
    db.add(kept)
    paths = [path for one in files if (path := attachments.delete(db, one))]
    db.flush()
    db.execute(sql_delete(SupplierOrder).where(SupplierOrder.id == order.id))  # its lines and history go with it
    db.expunge(order)
    return kept, paths


def search(db: Session, page: int, page_size: int) -> tuple[list[SupplierOrderTrash], int]:
    """The last deleted first."""
    table = SupplierOrderTrash
    query = select(table).options(joinedload(table.deleted_by)).order_by(table.id.desc())
    rows = db.scalars(query.offset((page - 1) * page_size).limit(page_size))
    return list(rows), db.scalar(select(func.count()).select_from(table))


def read(db: Session, trash_id: int) -> SupplierOrderTrash:
    kept = db.get(SupplierOrderTrash, trash_id)
    if kept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No está en la papelera")
    return kept
