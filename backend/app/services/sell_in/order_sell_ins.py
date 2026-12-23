"""What happens to the sell in of a Compras operation when the operation is cancelled, rejected or corrected.

Owner 23/12: "Que anule el sell in". Called by `pedidos_service`, the only place where an operation changes to those
states, in the same transaction as the change; nothing here commits.

- Cancelled or rejected: everything loaded on the operation is voided through each engine's own void step (its audit
  row carries the reason): invoice bonuses, invoice totals, purchases, totals waiting for their invoice, and what a
  brand bonus generated for it. Costo SI and what the supplier owes follow from their own triggers. Reopening the
  operation brings nothing back: its sell in is loaded again.
- A tactical keeps its lines of other operations (the voided ones leave it, as in a full edit); left with no line, it is
  voided.
- Already collected (its tactical has a collection), or a purchase that also covers an operation still alive: not
  touched, reported as to review.
- Corrected: the purchase is still alive under the operation that replaces it, so its sell in moves there.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.auditoria import TipoAccion
from app.models.pedido_compra import PedidoCompra
from app.models.sell_in import SellInBonoMarca, SellInCompra, SellInCompraItem, SellInCompraPedido
from app.models.tactical import Tactical, TacticalCobranza, TacticalFacturaPendiente, TacticalLineaFactura
from app.services import tacticals
from app.services.sell_in import aprobacion, bonos, bonos_crud, compras
from app.services.sell_in.pedidos_anulados import ESTADOS_EXCLUIDOS, hold

BONUS, GENERATED, PURCHASE, WAITING_TOTAL = "bonus", "generated", "purchase", "waiting_total"
COLLECTED, OTHER_ORDERS = "collected", "other_orders"


@dataclass(frozen=True)
class OrderSellIn:
    """One live sell in of an operation. `amount` is what it gives on this operation, in `currency`; None while an
    invoice bonus has generated nothing yet (`mode` and `value` say what it would give). `review_reason` is None when
    cancelling or rejecting the operation voids it, else why it is left for someone to review."""

    kind: str
    id: int
    description: str
    mode: str
    value: Optional[Decimal]
    amount: Optional[Decimal]
    currency: str
    tactical_id: Optional[int] = None
    tactical_name: Optional[str] = None
    review_reason: Optional[str] = None


def of_order(db: Session, order_id: int) -> list[OrderSellIn]:
    """Every live (active or pending approval) sell in of the operation, a fixed number of queries."""
    bonuses = (
        db.query(SellInBonoMarca)
        .filter(SellInBonoMarca.pedido_id == order_id, SellInBonoMarca.estado.in_(aprobacion.VIVAS))
        .order_by(SellInBonoMarca.id)
        .all()
    )
    generated = {c.bono_id: c for c in _generated(db, order_id)}
    purchases = _purchases(db, order_id)
    waiting = _waiting(db, order_id)
    invoice_bonus_ids = {b.id for b in bonuses}
    brand = {
        b.id: b
        for b in db.query(SellInBonoMarca).filter(SellInBonoMarca.id.in_(set(generated) - invoice_bonus_ids or {-1}))
    }
    names = dict(
        db.query(Tactical.id, Tactical.nombre).filter(
            Tactical.id.in_({r.tactical_id for r in (*bonuses, *brand.values(), *purchases, *waiting)} - {None} or {-1})
        )
    )
    collected = _collected(db, names)
    shared = _with_other_live_orders(db, [p.id for p in purchases], order_id)

    def row(kind: str, record, tactical_id: Optional[int], fallback: str, **values) -> OrderSellIn:
        return OrderSellIn(
            kind=kind,
            id=record.id,
            description=record.descripcion or fallback,
            tactical_id=tactical_id,
            tactical_name=names.get(tactical_id),
            **{"review_reason": COLLECTED if tactical_id in collected else None, **values},
        )

    rows = []
    for b in bonuses:
        purchase = generated.get(b.id)
        value = {"por_unidad": b.monto_unit, "porcentaje": b.porcentaje}.get(b.tipo, b.monto_total)
        rows.append(
            row(
                BONUS,
                b,
                b.tactical_id,
                "Bono por factura",
                mode=b.tipo,
                value=value,
                amount=purchase.monto_total if purchase is not None else None,
                currency=purchase.moneda if purchase is not None else b.moneda,
            )
        )
    for bonus_id, purchase in generated.items():
        if bonus_id in invoice_bonus_ids:
            continue
        bonus = brand.get(bonus_id)
        rows.append(
            row(
                GENERATED,
                purchase,
                bonus.tactical_id if bonus is not None else None,
                "Bono de marca",
                mode="monto_total",
                value=purchase.monto_total,
                amount=purchase.monto_total,
                currency=purchase.moneda,
            )
        )
    for p in purchases:
        review = COLLECTED if p.tactical_id in collected else OTHER_ORDERS if p.id in shared else None
        rows.append(
            row(
                PURCHASE,
                p,
                p.tactical_id,
                "Sell in de la factura",
                mode="monto_total",
                value=p.monto_total,
                amount=p.monto_total,
                currency=p.moneda,
                review_reason=review,
            )
        )
    for w in waiting:
        rows.append(
            row(
                WAITING_TOTAL,
                w,
                w.tactical_id,
                "Total que espera la factura",
                mode="monto_total",
                value=w.valor,
                amount=w.valor,
                currency=w.moneda,
            )
        )
    return rows


def lock(db: Session, order_id: int) -> None:
    """Before the operation changes: takes the tacticals with a sell in on it, by id, then its sell in. Every
    tactical writer takes them in that order, so the other way round could deadlock with one. A load holds it
    until it commits (`pedidos_anulados.hold`): this waits for it, and what it saved is then voided."""
    linked = db.query(SellInCompraPedido.compra_id).filter(SellInCompraPedido.pedido_compra_id == order_id)
    ids = {
        i
        for query in (
            db.query(SellInBonoMarca.tactical_id).filter(SellInBonoMarca.pedido_id == order_id),
            db.query(SellInCompra.tactical_id).filter(SellInCompra.id.in_(linked)),
            db.query(TacticalFacturaPendiente.tactical_id).filter(TacticalFacturaPendiente.pedido_id == order_id),
        )
        for (i,) in query.distinct()
        if i is not None
    }
    if ids:
        db.query(Tactical.id).filter(Tactical.id.in_(ids)).order_by(Tactical.id).with_for_update().all()
    hold(db, [order_id], exclusive=True)


def void_for_order(db: Session, order: PedidoCompra, user_id: int, reason: Optional[str]) -> dict[str, list[dict]]:
    """Voids the sell in of an operation just cancelled or rejected (its new state already flushed, so a load running
    at the same time is either seen here or refused). Returns what the operation's event keeps: `anulados` and
    `a_revisar`; empty when it had none."""
    lock(db, order.id)
    rows = of_order(db, order.id)
    if not rows:
        return {}
    comment = f"Pedido {order.numero} {order.estado}" + (f": {reason}" if reason else "")
    voided = [r for r in rows if r.review_reason is None]
    by_kind: dict[str, list[int]] = defaultdict(list)
    for r in voided:
        by_kind[r.kind].append(r.id)

    for bonus_id in by_kind[BONUS]:
        bonos_crud.anular_bono_sin_commit(db, bonus_id, user_id, comment, es_masivo=True)
    generated_ids = [
        c.id for c in _generated(db, order.id) if c.bono_id in set(by_kind[BONUS]) or c.id in set(by_kind[GENERATED])
    ]
    _void_generated(db, generated_ids, user_id, comment)
    for purchase_id in by_kind[PURCHASE]:
        compras.anular_compra_sin_commit(db, purchase_id, user_id, comment, es_masivo=True)
    if by_kind[WAITING_TOTAL]:
        db.query(TacticalFacturaPendiente).filter(TacticalFacturaPendiente.id.in_(by_kind[WAITING_TOTAL])).update(
            {"estado": "anulada"}, synchronize_session="fetch"
        )
    db.flush()

    lines: dict[int, list[OrderSellIn]] = defaultdict(list)
    for r in voided:
        if (
            r.tactical_id is not None and r.kind != GENERATED
        ):  # a brand bonus stays a line: only this invoice's part goes
            lines[r.tactical_id].append(r)
    for tactical_id in sorted(lines):
        _take_out_of_tactical(db, tactical_id, lines[tactical_id], user_id, comment)
    return {
        "anulados": [_ref(r) for r in voided],
        "a_revisar": [_ref(r) for r in rows if r.review_reason is not None],
    }


def move_to_order(
    db: Session, order: PedidoCompra, replacement: PedidoCompra, user_id: int, reason: Optional[str]
) -> list[dict]:
    """The operation was corrected: its live sell in, collected or not, goes to the one that replaces it. What was
    voided before stays in the old one's history. Returns what moved, for the operation's event."""
    lock(db, order.id)
    rows = of_order(db, order.id)
    if not rows:
        return []
    comment = f"Pedido {order.numero} corregido, lo reemplaza {replacement.numero}" + (f": {reason}" if reason else "")
    for bonus_id in [r.id for r in rows if r.kind == BONUS]:
        bonus = db.get(SellInBonoMarca, bonus_id)
        before = bonos_crud._valores(db, bonus)
        bonus.pedido_id = replacement.id
        db.flush()
        bonos_crud._audit(db, TipoAccion.SELL_IN_BONO_EDITADO, user_id, before, bonos_crud._valores(db, bonus), comment)
    generated = _generated(db, order.id)
    for purchase in generated:
        purchase.bono_pedido_id = replacement.id
    purchase_ids = [p.id for p in generated] + [r.id for r in rows if r.kind == PURCHASE]
    if purchase_ids:
        db.query(SellInCompraPedido).filter(
            SellInCompraPedido.pedido_compra_id == order.id, SellInCompraPedido.compra_id.in_(purchase_ids)
        ).update({"pedido_compra_id": replacement.id}, synchronize_session="fetch")
    for waiting in _waiting(db, order.id):
        waiting.pedido_id = replacement.id
    db.flush()
    for tactical_id in sorted({r.tactical_id for r in rows if r.kind in (PURCHASE, WAITING_TOTAL)} - {None}):
        moved = {"tactical_id": tactical_id, "pedido_compra_id": replacement.id}
        before = {"tactical_id": tactical_id, "pedido_compra_id": order.id}
        tacticals._audit(db, TipoAccion.TACTICAL_EDITADO, user_id, moved, comment, before)
    return [_ref(r) for r in rows]


# --- steps --------------------------------------------------------------------------------------------------------


def _generated(db: Session, order_id: int) -> list[SellInCompra]:
    """The live purchases bonuses generated for the operation."""
    return (
        db.query(SellInCompra)
        .filter(
            SellInCompra.origen == bonos.ORIGEN,
            SellInCompra.bono_pedido_id == order_id,
            SellInCompra.estado.in_(aprobacion.VIVAS),
        )
        .order_by(SellInCompra.id)
        .all()
    )


def _purchases(db: Session, order_id: int) -> list[SellInCompra]:
    """The live purchases loaded on the operation (by hand, or a tactical's invoice total)."""
    linked = db.query(SellInCompraPedido.compra_id).filter(SellInCompraPedido.pedido_compra_id == order_id)
    return (
        db.query(SellInCompra)
        .filter(
            SellInCompra.origen != bonos.ORIGEN,
            SellInCompra.estado.in_(aprobacion.VIVAS),
            SellInCompra.id.in_(linked),
        )
        .order_by(SellInCompra.id)
        .all()
    )


def _waiting(db: Session, order_id: int) -> list[TacticalFacturaPendiente]:
    return (
        db.query(TacticalFacturaPendiente)
        .filter(TacticalFacturaPendiente.pedido_id == order_id, TacticalFacturaPendiente.estado == "pendiente")
        .order_by(TacticalFacturaPendiente.id)
        .all()
    )


def _collected(db: Session, tactical_ids: Iterable[int]) -> set[int]:
    ids = list(tactical_ids)
    if not ids:
        return set()
    return {i for (i,) in db.query(TacticalCobranza.tactical_id).filter(TacticalCobranza.tactical_id.in_(ids))}


def _with_other_live_orders(db: Session, purchase_ids: list[int], order_id: int) -> set[int]:
    """The purchases that also cover another operation that is neither cancelled nor rejected."""
    if not purchase_ids:
        return set()
    return {
        i
        for (i,) in db.query(SellInCompraPedido.compra_id)
        .join(PedidoCompra, PedidoCompra.id == SellInCompraPedido.pedido_compra_id)
        .filter(
            SellInCompraPedido.compra_id.in_(purchase_ids),
            PedidoCompra.id != order_id,
            PedidoCompra.estado.notin_(ESTADOS_EXCLUIDOS),
        )
    }


def _void_generated(db: Session, purchase_ids: list[int], user_id: int, comment: str) -> None:
    """The step the bonus reconcile would take on its next run, taken now with who did it and why."""
    if not purchase_ids:
        return
    rows = (
        db.query(SellInCompra)
        .filter(SellInCompra.id.in_(purchase_ids), SellInCompra.estado.in_(aprobacion.VIVAS))
        .order_by(SellInCompra.id)
        .populate_existing()
        .with_for_update()
        .all()
    )
    for purchase in rows:
        purchase.estado = aprobacion.ANULADA
        items = (
            db.query(SellInCompraItem)
            .filter(SellInCompraItem.compra_id == purchase.id)
            .order_by(SellInCompraItem.id)
            .all()
        )
        compras.audit(db, purchase, items, TipoAccion.SELL_IN_COMPRA_ANULADA, user_id, motivo=comment, es_masivo=True)


def _take_out_of_tactical(db: Session, tactical_id: int, voided: list[OrderSellIn], user_id: int, comment: str) -> None:
    """The voided lines leave the tactical and the rest are numbered from 1 again, as a full edit without them would
    leave it, but it stays approved: nothing that remains changed. With no line left the tactical is voided, keeping
    them (`tacticals.anular`)."""
    ids = {kind: [r.id for r in voided if r.kind == kind] for kind in (BONUS, PURCHASE, WAITING_TOTAL)}
    trace = {
        "tactical_id": tactical_id,
        "bono_ids": ids[BONUS],
        "compra_ids": ids[PURCHASE],
        "factura_pendiente_ids": ids[WAITING_TOTAL],
    }
    waiting = db.query(TacticalFacturaPendiente).filter(
        TacticalFacturaPendiente.tactical_id == tactical_id, TacticalFacturaPendiente.estado == "pendiente"
    )
    if not any(tacticals._lineas_de(db, tactical_id).values()) and waiting.first() is None:
        db.query(Tactical).filter(Tactical.id == tactical_id).update({"estado": "anulado"}, synchronize_session="fetch")
        tacticals._audit(db, TipoAccion.TACTICAL_ANULADO, user_id, trace, comment)
        return
    loose = {"tactical_id": None, "tactical_linea": None}
    for model, kind in ((SellInBonoMarca, BONUS), (SellInCompra, PURCHASE)):
        if ids[kind]:
            db.query(model).filter(model.id.in_(ids[kind])).update(loose, synchronize_session="fetch")
    if ids[WAITING_TOTAL]:  # it applied nothing and cannot exist without its tactical
        db.query(TacticalFacturaPendiente).filter(TacticalFacturaPendiente.id.in_(ids[WAITING_TOTAL])).delete(
            synchronize_session="fetch"
        )
    _renumber(db, tactical_id)
    bonos._cabeceras_por_factura(db, {tactical_id})
    tacticals._audit(
        db, TipoAccion.TACTICAL_EDITADO, user_id, {"tactical_id": tactical_id, "lineas_anuladas": trace}, comment
    )


def _renumber(db: Session, tactical_id: int) -> None:
    """Lines 1..N with no gap, in their order: the edit screens address a line by its position. A total already
    applied is read as the purchase it became, so its waiting row does not count as a line."""

    def rows(model, *where):
        query = db.query(model).filter(model.tactical_id == tactical_id, *where)
        return query.filter(model.estado != "aplicada") if model is TacticalFacturaPendiente else query

    models = (SellInBonoMarca, SellInCompra, TacticalFacturaPendiente)
    numbers = sorted({n for m in models for (n,) in rows(m).with_entities(m.tactical_linea).distinct()})
    db.query(TacticalLineaFactura).filter(
        TacticalLineaFactura.tactical_id == tactical_id, TacticalLineaFactura.tactical_linea.notin_(numbers)
    ).delete(synchronize_session="fetch")
    for new, old in enumerate(numbers, start=1):  # ascending: a number is always free when it is taken
        if new == old:
            continue
        for m in (*models, TacticalLineaFactura):
            rows(m, m.tactical_linea == old).update({"tactical_linea": new}, synchronize_session="fetch")
    db.flush()


def _ref(row: OrderSellIn) -> dict:
    """What the operation's event keeps: which one, never its values, since every reader of the operation gets its
    events. The audit rows hold the rest."""
    return {"kind": row.kind, "id": row.id, "tactical_id": row.tactical_id}
