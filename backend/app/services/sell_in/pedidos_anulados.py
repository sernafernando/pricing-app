"""Compras operations that take no sell in: cancelled or rejected (owner 23/12: "en sellin te deja aplicar sellins a
pedidos anulados o rechazados").

Checked where a sell in is put on an operation (a load, an edit that brings a new operation in) and where it starts
applying (an approval), by the callers and not by the engines' shared steps. An operation cancelled or rejected AFTER it
got its sell in has it voided or paused (`order_sell_ins`); only what was already collected stays on it, to review.

An operation sent back to be corrected (owner 23/12: "si es para modificarlo no debería perderse, hay que actualizarlo y
ver que aplique realmente") keeps its sell in PAUSED until it is approved again: nothing of it counts and none is
approved meanwhile. So does one a correction created that waits for approval. No column says it: its own events do.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models.compra_evento import CompraEvento
from app.models.pedido_compra import PedidoCompra
from app.models.tactical import TacticalCobranza

ESTADOS_EXCLUIDOS = frozenset({"cancelado", "rechazado"})
# The states an operation sent back goes through until it is approved again.
PAUSABLE = frozenset({"rechazado", "borrador", "pendiente_aprobacion"})
SENT_BACK_EVENTS = ("rechazado", "creado_por_correccion_de")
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


def sent_back_at(db: Session, pedido_ids: Iterable[int]) -> dict[int, datetime]:
    """When each operation was last sent back to be corrected, or created by a correction; absent when never."""
    ids = set(pedido_ids)
    if not ids:
        return {}
    e = CompraEvento
    return dict(
        db.query(e.entidad_id, func.max(e.created_at))
        .filter(e.entidad_tipo == e.ENTIDAD_TIPO_PEDIDO, e.entidad_id.in_(ids), e.tipo.in_(SENT_BACK_EVENTS))
        .group_by(e.entidad_id)
        .all()
    )


def paused(db: Session, pedido_ids: Iterable[int]) -> set[int]:
    """Those sent back and not approved since: their sell in does not count until they are."""
    ids = {i for i in pedido_ids if i is not None}
    if not ids:
        return set()
    waiting = db.query(PedidoCompra.id).filter(PedidoCompra.id.in_(ids), PedidoCompra.estado.in_(PAUSABLE))
    return set(sent_back_at(db, [i for (i,) in waiting]))


def frozen(db: Session, pairs: Iterable[tuple[Optional[int], int]]) -> set[tuple[int, int]]:
    """The `(tactical_id, pedido_id)` whose sell in was collected before the operation was cancelled or sent back: that
    money is not touched by anything, someone reviews it (owner 23/12)."""
    wanted = {(t, p) for t, p in pairs if t is not None}
    if not wanted:
        return set()
    collected = dict(
        db.query(TacticalCobranza.tactical_id, TacticalCobranza.created_at).filter(
            TacticalCobranza.tactical_id.in_({t for t, _ in wanted})
        )
    )
    wanted = {(t, p) for t, p in wanted if t in collected}
    if not wanted:
        return set()
    orders = {p for _, p in wanted}
    out = {
        i
        for (i,) in db.query(PedidoCompra.id).filter(
            PedidoCompra.id.in_(orders), PedidoCompra.estado.in_(ESTADOS_EXCLUIDOS)
        )
    }
    back = sent_back_at(db, orders)
    return {(t, p) for t, p in wanted if p in out or (p in back and collected[t] <= back[p])}


def rechazo_al_aprobar(db: Session, pedido_ids: Iterable[Optional[int]]) -> Optional[str]:
    """`rechazo` for an approval, which also waits for an operation sent back to be approved again."""
    ids = {i for i in pedido_ids if i is not None}
    mensaje = rechazo(db, ids, lock=True)
    if mensaje is not None:
        return mensaje
    en_pausa = paused(db, ids)
    if not en_pausa:
        return None
    numeros = [n for (n,) in db.query(PedidoCompra.numero).filter(PedidoCompra.id.in_(en_pausa)).order_by("id")]
    if len(numeros) == 1:
        return f"El pedido {numeros[0]} está en corrección: su sell in se revisa cuando se apruebe el pedido"
    return f"Los pedidos {', '.join(numeros)} están en corrección: su sell in se revisa cuando se aprueben"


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
