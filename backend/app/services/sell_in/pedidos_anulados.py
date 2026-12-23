"""Compras operations that take no sell in: cancelled or rejected (owner 23/12: "en sellin te deja aplicar sellins a
pedidos anulados o rechazados").

Checked where a sell in is put on an operation (a load, an edit that brings a new operation in) and where it starts
applying (an approval), by the callers and not by the engines' shared steps. An operation cancelled or rejected AFTER it
got its sell in has it voided (`order_sell_ins`); only what was already collected stays on it, to review.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.pedido_compra import PedidoCompra

ESTADOS_EXCLUIDOS = frozenset({"cancelado", "rechazado"})
LOCK_NAMESPACE = 0x5E14  # the next one after sell in's and sell out's own
_HOLD_SHARED = text("SELECT pg_advisory_xact_lock_shared(:ns, :id)")
_HOLD_EXCLUSIVE = text("SELECT pg_advisory_xact_lock(:ns, :id)")


def hold(db: Session, pedido_ids: Iterable[int], *, exclusive: bool = False) -> None:
    """Holds the sell in of these operations until the transaction ends: shared by who loads or approves one, exclusive
    for who cancels, rejects or corrects the operation. An advisory lock and not the operation's row, which other
    jobs write all the time: linking its invoice while a save is open neither waits for it nor makes it wait."""
    if db.get_bind().dialect.name != "postgresql":
        return
    sql = _HOLD_EXCLUSIVE if exclusive else _HOLD_SHARED
    for pedido_id in sorted(pedido_ids):
        db.execute(sql, {"ns": LOCK_NAMESPACE, "id": pedido_id})


def _reemplazo(db: Session, pedido_id: int) -> Optional[str]:
    """The number of the operation that replaced this one when it was corrected (the last one, corrected again or
    not); None when nothing did, or when that one takes no sell in either."""
    numero, estado, vistos = None, None, set()
    siguiente = pedido_id
    while siguiente is not None and siguiente not in vistos:
        vistos.add(siguiente)
        numero, estado, siguiente = (
            db.query(PedidoCompra.numero, PedidoCompra.estado, PedidoCompra.corregido_a_id)
            .filter(PedidoCompra.id == siguiente)
            .one()
        )
    return None if estado in ESTADOS_EXCLUIDOS else numero


def rechazo(db: Session, pedido_ids: Iterable[Optional[int]], *, lock: bool = False) -> Optional[str]:
    """The message that refuses these operations, naming every cancelled or rejected one with its state and the
    operation that replaced it; None when all may take a sell in. One that does not exist is not this check's.

    `lock` (every write): the operations cannot be cancelled until the caller commits, so the cancellation either is
    seen here or sees what is being saved and voids it (`order_sell_ins.void_for_order`)."""
    ids = {i for i in pedido_ids if i is not None}
    if not ids:
        return None
    if lock:
        hold(db, ids)
    anulados = (
        db.query(PedidoCompra.id, PedidoCompra.numero, PedidoCompra.estado)
        .filter(PedidoCompra.id.in_(ids), PedidoCompra.estado.in_(ESTADOS_EXCLUIDOS))
        .order_by(PedidoCompra.id)
        .all()
    )
    if not anulados:
        return None
    detalles = []
    for pedido_id, numero, estado in anulados:
        reemplazo = _reemplazo(db, pedido_id) if estado == "cancelado" else None
        detalles.append((numero, estado, f", lo reemplaza {reemplazo}" if reemplazo else ""))
    if len(detalles) == 1:
        numero, estado, extra = detalles[0]
        return f"El pedido {numero} está {estado}{extra}: no puede llevar sell in"
    return "Estos pedidos no pueden llevar sell in: " + ", ".join(f"{n} ({e}{x})" for n, e, x in detalles)
