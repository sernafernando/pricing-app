"""What happens to the sell in of a Compras operation when the operation is cancelled, rejected or corrected.

Owner 23/12: "Que anule el sell in". Called by `pedidos_service`, the only place where an operation changes to those
states, in the same transaction as the change; nothing here commits.

- Cancelled, or deleted: everything loaded on the operation is voided through each engine's own void step (its audit
  row carries the reason): invoice bonuses, invoice totals, purchases, totals waiting for their invoice, and what a
  brand bonus generated for it. Costo SI and what the supplier owes follow from their own triggers.
- Rejected, that is, sent back to be corrected (owner 23/12: "si es para modificarlo no debería perderse, hay que
  actualizarlo y ver que aplique realmente"): `pause`. Nothing of it counts until the operation is approved again, when
  `recheck` brings each one to the operation as it is then, by the steps and checks of a load, and voids what no
  longer applies. `preview` is that same run rolled back: what the approver reads first.
- A tactical keeps its lines of other operations (the voided ones leave it, as in a full edit); left with no line, it is
  voided.
- Already collected (its tactical has a collection), or a purchase that also covers an operation still alive: not
  touched, reported as to review.
- Corrected: the purchase is still alive under the operation that replaces it, so its sell in moves there,
  checked on the spot when the new one is born approved, else paused until it is.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.auditoria import TipoAccion
from app.models.compra_evento import CompraEvento
from app.models.pedido_compra import PedidoCompra
from app.models.sell_in import SellInBonoMarca, SellInCompra, SellInCompraItem, SellInCompraPedido
from app.models.tactical import Tactical, TacticalCobranza, TacticalFacturaPendiente, TacticalLineaFactura
from app.services import tacticals
from app.services.sell_in import aprobacion, bonos, bonos_crud, compras, facturas_elegidas
from app.services.sell_in.compras import SellInError
from app.services.sell_in.pedidos_anulados import hold

BONUS, GENERATED, PURCHASE, WAITING_TOTAL = "bonus", "generated", "purchase", "waiting_total"
COLLECTED, OTHER_ORDERS = "collected", "other_orders"
# What approving a corrected operation does with each sell in (`recheck`).
APPLIES, PARTIAL, WAITING, PENDING_APPROVAL, VOIDED, REVIEW = (
    "applies",
    "partial",
    "waiting",
    "pending_approval",
    "voided",
    "review",
)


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
    check: Optional[str] = None  # only on an operation being corrected, or one approved with something to review
    check_reason: Optional[str] = None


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
    """Before the operation changes: takes the tacticals with a sell in on it, by id, the purchases loaded by
    hand on it, then its sell in. Every writer takes them in that order, so the other way round could deadlock with
    one. A load holds it until it commits (`pedidos_anulados.hold`): this waits for it, and what it saved is then
    voided. The purchases make two operations that share one take turns: the last one cancelled sees the other already
    out and voids it."""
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
    _lock_loose_purchases(db, order_id)
    hold(db, [order_id], exclusive=True)
    _lock_loose_purchases(db, order_id)  # one saved by the load this waited for


def take_turn(db: Session, order: PedidoCompra) -> None:
    """The start of every step on an order, before looking at it: two people at once go one after the other, and the
    second one reads what the first one left instead of repeating its effects on the current account."""
    lock(db, int(order.id))
    db.refresh(order)


def _lock_loose_purchases(db: Session, order_id: int) -> None:
    """The purchases with no tactical to wait on."""
    linked = db.query(SellInCompraPedido.compra_id).filter(SellInCompraPedido.pedido_compra_id == order_id)
    db.query(SellInCompra.id).filter(SellInCompra.id.in_(linked), SellInCompra.tactical_id.is_(None)).order_by(
        SellInCompra.id
    ).with_for_update().all()


def blocks_delete(db: Session, order_ids: Iterable[int]) -> set[int]:
    """Which of these operations have a sell in that cannot be voided with them (collected, or shared with another live
    operation): they cannot be deleted, or the purchase a bonus generated would stay without its operation and the
    worker would void it, collected or not. A fixed number of queries."""
    ids = set(order_ids)
    if not ids:
        return set()
    b, c, link, w = SellInBonoMarca, SellInCompra, SellInCompraPedido, TacticalFacturaPendiente
    live = c.estado.in_(aprobacion.VIVAS)
    owners = [
        *db.query(b.pedido_id, b.tactical_id).filter(b.pedido_id.in_(ids), b.estado.in_(aprobacion.VIVAS)),
        *db.query(c.bono_pedido_id, b.tactical_id).join(b, b.id == c.bono_id).filter(c.bono_pedido_id.in_(ids), live),
        *db.query(w.pedido_id, w.tactical_id).filter(w.pedido_id.in_(ids), w.estado == "pendiente"),
    ]
    purchases = (
        db.query(link.pedido_compra_id, c.id, c.tactical_id)
        .join(c, c.id == link.compra_id)
        .filter(link.pedido_compra_id.in_(ids), live, c.origen != bonos.ORIGEN)
        .all()
    )
    owners += [(order_id, tactical_id) for order_id, _, tactical_id in purchases]
    collected = _collected(db, {t for _, t in owners} - {None})
    blocked = {int(order_id) for order_id, tactical_id in owners if tactical_id in collected}
    alive: dict[int, set[int]] = defaultdict(set)
    if purchases:
        for purchase_id, order_id in (
            db.query(link.compra_id, link.pedido_compra_id)
            .join(PedidoCompra, PedidoCompra.id == link.pedido_compra_id)
            .filter(link.compra_id.in_({i for _, i, _ in purchases}), PedidoCompra.estado != "cancelado")
        ):
            alive[purchase_id].add(order_id)
    return blocked | {int(order_id) for order_id, i, _ in purchases if alive[i] - {order_id}}


def void_for_order(
    db: Session, order: PedidoCompra, user_id: int, reason: Optional[str], action: str = "cancelado"
) -> dict[str, list[dict]]:
    """Voids the sell in of an operation just cancelled (its new state already flushed, so a load running at the same
    time is either seen here or refused) or about to be deleted. Returns what the operation's event keeps: `anulados`
    and `a_revisar`; empty when it had none."""
    lock(db, order.id)
    rows = of_order(db, order.id)
    if not rows:
        return {}
    voided = [r for r in rows if r.review_reason is None]
    _void(db, order.id, voided, user_id, f"Pedido {order.numero} {action}" + (f": {reason}" if reason else ""))
    return {
        "anulados": [_ref(r) for r in voided],
        "a_revisar": [_ref(r) for r in rows if r.review_reason is not None],
    }


def _void(db: Session, order_id: int, voided: list[OrderSellIn], user_id: int, comment: str) -> None:
    by_kind: dict[str, list[int]] = defaultdict(list)
    for r in voided:
        by_kind[r.kind].append(r.id)

    for bonus_id in by_kind[BONUS]:
        bonos_crud.anular_bono_sin_commit(db, bonus_id, user_id, comment, es_masivo=True)
    generated_ids = [
        c.id for c in _generated(db, order_id) if c.bono_id in set(by_kind[BONUS]) or c.id in set(by_kind[GENERATED])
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
        # a brand bonus stays a line: only this invoice's part goes
        if r.tactical_id is not None and r.kind != GENERATED:
            lines[r.tactical_id].append(r)
    for tactical_id in sorted(lines):
        _take_out_of_tactical(db, tactical_id, lines[tactical_id], user_id, comment)


def pause(db: Session, order: PedidoCompra, user_id: int, reason: Optional[str]) -> dict[str, list[dict]]:
    """The operation was sent back to be corrected: its sell in is kept and stops counting. A purchase waits as one not
    approved yet, which no money reader takes; what the bonuses generated is voided, as the reconcile would, and comes
    back recalculated. Returns what the event keeps, `en_pausa` (what `recheck` starts again) and `a_revisar`."""
    lock(db, order.id)
    rows = of_order(db, order.id)
    if not rows:
        return {}
    comment = f"Pedido {order.numero} en corrección" + (f": {reason}" if reason else "")
    mine = [r for r in rows if r.review_reason is None]
    moved = aprobacion.cambiar_lineas(
        db, compra_ids=[r.id for r in mine if r.kind == PURCHASE], de=aprobacion.ACTIVA, a=aprobacion.PENDIENTE
    )["compra_ids"]
    if moved:
        aprobacion.auditar(db, TipoAccion.TACTICAL_A_PENDIENTE, user_id, {"compra_ids": moved}, comment)
    bonus_ids = {r.id for r in mine if r.kind == BONUS}
    generated_ids = {r.id for r in mine if r.kind == GENERATED}
    _void_generated(
        db,
        [c.id for c in _generated(db, order.id) if c.bono_id in bonus_ids or c.id in generated_ids],
        user_id,
        comment,
    )
    db.flush()
    invoiced = dict(tacticals._facturado(db, order.id))
    paused_refs = [_ref(r) for r in mine if r.kind != PURCHASE or r.id in moved]
    for ref in paused_refs:
        if ref["kind"] == PURCHASE:
            ref["whole_items"] = [i for i, n in _units(db, ref["id"]).items() if invoiced.get(i) == n]
    return {
        "en_pausa": paused_refs,
        "a_revisar": [_ref(r) for r in rows if r.review_reason is not None],
    }


def recheck(
    db: Session, order: PedidoCompra, user_id: int, *, void: bool = True
) -> tuple[list[OrderSellIn], dict[str, list[dict]]]:
    """The corrected operation was just approved (state flushed): each sell in on it is brought to what the operation
    is now and checked by the same steps as a load, and starts counting again; what does not apply any more is voided
    with its reason (`void=False`: only told, nothing is lost unseen). What was collected is not touched. Returns every
    one with its `check`, and what the event keeps."""
    lock(db, order.id)
    was_paused: dict[tuple[str, int], dict] = {}
    for ref in _event_refs(db, order.id, "en_pausa"):  # newest first: the last pause counts
        was_paused.setdefault((ref["kind"], ref["id"]), ref)
    had = {c.bono_id: (c.id, _items(db, c.id)) for c in _generated(db, order.id, any_state=True)}
    checks: dict[tuple[str, int], tuple[str, Optional[str]]] = {}
    refused: list[OrderSellIn] = []
    before = of_order(db, order.id)
    approved = {
        i
        for (i,) in db.query(Tactical.id).filter(
            Tactical.id.in_({r.tactical_id for r in before} - {None} or {-1}), Tactical.estado == "activo"
        )
    }
    for row in before:
        if row.kind != PURCHASE:
            continue
        if row.review_reason is not None:
            if (PURCHASE, row.id) in was_paused:  # collected while it was paused: it counts again, as it was
                aprobacion.cambiar_lineas(db, compra_ids=[row.id], de=aprobacion.PENDIENTE, a=aprobacion.ACTIVA)
            continue
        purchase = db.get(SellInCompra, row.id)
        starts = (
            purchase.estado == aprobacion.ACTIVA
            or (row.tactical_id in approved)
            or (row.tactical_id is None and (PURCHASE, row.id) in was_paused)
        )
        try:
            whole = set(was_paused.get((PURCHASE, row.id), {}).get("whole_items", []))
            key, lost = _update_purchase(db, order, purchase, whole, user_id)
        except (SellInError, tacticals.TacticalError) as exc:
            refused.append(replace(row, check=VOIDED, check_reason=str(exc)))
            continue
        if key[0] == PURCHASE and starts:
            aprobacion.cambiar_lineas(db, compra_ids=[row.id], de=aprobacion.PENDIENTE, a=aprobacion.ACTIVA)
        checks[key] = (WAITING, None) if key[0] != PURCHASE else _applied(lost, starts)

    # The bonuses and the totals waiting for their invoice: the steps the `sell_in.bono` worker takes on this operation.
    waiting_error = None
    try:
        with db.begin_nested():
            tacticals.aplicar_facturas_pendientes(db, [order.id])
    except (SellInError, tacticals.TacticalError) as exc:
        waiting_error = str(exc)
    result = bonos.reconciliar(db, pedido_ids=[order.id])
    db.flush()

    generated = {c.id: c.bono_id for c in _generated(db, order.id)}
    invoiced = order.fecha_factura is not None and bool(tacticals._facturado(db, order.id))
    refused_ids = {r.id for r in refused}
    rows = list(refused)
    for row in of_order(db, order.id):
        if row.kind == PURCHASE and row.id in refused_ids:
            continue
        check = checks.get((row.kind, row.id))
        if check is None:
            check = _check(db, order, row, result, generated, had, invoiced, waiting_error)
        rows.append(replace(row, check=check[0], check_reason=check[1]))
    rows += _brand_bonuses_gone(db, order.id, was_paused, set(generated))

    gone = [r for r in rows if r.check == VOIDED]
    if void:
        for row in gone:
            if row.kind != GENERATED:
                _void(db, order.id, [row], user_id, f"Pedido {order.numero} corregido: {row.check_reason}")
    kept = {
        "aplican": [_ref(r) for r in rows if r.check in (APPLIES, PARTIAL, WAITING, PENDING_APPROVAL)],
        "anulados": [_ref(r) for r in gone] if void else [],
        "a_revisar": [_ref(r) for r in rows if r.check == REVIEW or (r.check == VOIDED and not void)],
    }
    return rows, kept if rows else {}


def preview(db: Session, order: PedidoCompra, user_id: int) -> list[OrderSellIn]:
    """What approving the operation would do with its sell in: `recheck` itself, rolled back."""
    if not of_order(db, order.id) and not _event_refs(db, order.id, "en_pausa"):
        return []
    point = db.begin_nested()
    try:
        order.estado = "aprobado"
        db.flush()
        return recheck(db, order, user_id, void=False)[0]
    finally:
        point.rollback()


def fingerprint(rows: Iterable[OrderSellIn]) -> str:
    """What the approver read, to compare with what approving is about to do: every sell in with its outcome, reason
    and amount. Without ids: a row the preview made (rolled back) gets another one when it is made for real."""
    read = sorted(
        repr(
            (
                r.kind,
                r.tactical_id,
                r.description,
                r.currency,
                _plain(r.amount),
                r.review_reason,
                r.check,
                r.check_reason,
            )
        )
        for r in rows
    )
    return hashlib.sha256("\n".join(read).encode()).hexdigest()


def _plain(amount: Optional[Decimal]) -> Optional[str]:
    return None if amount is None else f"{Decimal(amount):.2f}"


def to_review(db: Session, order_id: int) -> list[OrderSellIn]:
    """The operation's live sell in; what its last approval left for someone to review is marked."""
    flagged = {(r["kind"], r["id"]) for r in _event_refs(db, order_id, "a_revisar", last=True)}
    return [replace(r, check=REVIEW) if (r.kind, r.id) in flagged else r for r in of_order(db, order_id)]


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


def _generated(db: Session, order_id: int, *, any_state: bool = False) -> list[SellInCompra]:
    """The live purchases bonuses generated for the operation (`any_state`: the voided ones too)."""
    query = db.query(SellInCompra).filter(SellInCompra.origen == bonos.ORIGEN, SellInCompra.bono_pedido_id == order_id)
    if not any_state:
        query = query.filter(SellInCompra.estado.in_(aprobacion.VIVAS))
    return query.order_by(SellInCompra.id).all()


def _units(db: Session, purchase_id: int) -> dict[int, int]:
    rows = db.query(SellInCompraItem.item_id, SellInCompraItem.cantidad)
    return {item_id: units for item_id, units in rows.filter(SellInCompraItem.compra_id == purchase_id)}


def _items(db: Session, purchase_id: int) -> set[int]:
    return {i for (i,) in db.query(SellInCompraItem.item_id).filter(SellInCompraItem.compra_id == purchase_id)}


def _event_refs(db: Session, order_id: int, key: str, *, last: bool = False) -> list[dict]:
    """The sell ins the operation's events name under `key`; `last`: only the newest event that names any sell in."""
    rows = db.query(CompraEvento.payload).filter(
        CompraEvento.entidad_tipo == CompraEvento.ENTIDAD_TIPO_PEDIDO, CompraEvento.entidad_id == order_id
    )
    found = [p["sell_in"] for (p,) in rows.order_by(CompraEvento.id.desc()) if p and p.get("sell_in")]
    return [ref for sell_in in (found[:1] if last else found) for ref in sell_in.get(key, [])]


def _applied(lost: set[int], starts: bool) -> tuple[str, Optional[str]]:
    reason = None
    if lost:
        reason = (
            "1 producto ya no está en el pedido"
            if len(lost) == 1
            else f"{len(lost)} productos ya no están en el pedido"
        )
    if not starts:
        return PENDING_APPROVAL, reason
    return (PARTIAL if lost else APPLIES), reason


def _update_purchase(
    db: Session, order: PedidoCompra, purchase: SellInCompra, whole: set[int], user_id: int
) -> tuple[tuple[str, int], set[int]]:
    """Brings the purchase to the operation's supplier, invoice date, rate, products and units, by the steps of a load.
    Returns which row holds it now and the products it lost. A tactical's total whose operation has no invoice any
    more waits for it again. Units loaded by hand follow the invoice up only for `whole` products, the ones it covered
    entirely: a sell in given for some units is never made bigger. Raises what a load would answer when it cannot apply."""
    units = _units(db, purchase.id)
    before = set(units)
    picked = facturas_elegidas.de_linea(db, purchase.tactical_id, purchase.tactical_linea)
    lines = tacticals._facturado(db, order.id, picked) if order.fecha_factura is not None else []
    header = {"proveedor_id": order.proveedor_id}
    if order.fecha_factura is None or not tacticals._facturado(db, order.id):
        if purchase.tactical_id is not None:
            return (WAITING_TOTAL, _back_to_waiting(db, order, purchase, user_id)), set()
        lines = list(units.items())  # nothing invoiced to compare with: the units loaded by hand stay
    else:
        header["fecha_compra"] = order.fecha_factura
        if purchase.tactical_id is None:
            lines = [(i, now if i in whole else min(now, units[i])) for i, now in lines if i in units]
        elif purchase.moneda == "ARS":
            header["tipo_cambio"] = order.tipo_cambio
    if not lines:
        raise SellInError("Ninguno de sus productos está en la factura del pedido")
    compras.actualizar_compra_sin_commit(db, purchase, lines, order.id, user_id, **header)
    return (PURCHASE, purchase.id), before - {item_id for item_id, _ in lines}


def _back_to_waiting(db: Session, order: PedidoCompra, purchase: SellInCompra, user_id: int) -> int:
    line = {"tactical_id": purchase.tactical_id, "tactical_linea": purchase.tactical_linea}
    compras.anular_compra_sin_commit(
        db, purchase.id, user_id, f"Pedido {order.numero} corregido: vuelve a esperar la factura", es_masivo=True
    )
    waiting = TacticalFacturaPendiente(
        **line,
        pedido_id=order.id,
        valor=purchase.monto_total,
        moneda=purchase.moneda,
        tipo_cambio=purchase.tipo_cambio if purchase.moneda == "USD" else None,
        descripcion=purchase.descripcion,
        usuario_id=purchase.usuario_id,
    )
    db.add(waiting)
    purchase.tactical_id = purchase.tactical_linea = None  # the line is the waiting row now
    db.flush()
    return waiting.id


def _check(
    db: Session,
    order: PedidoCompra,
    row: OrderSellIn,
    result: bonos.ReconcileResult,
    generated: dict[int, int],
    had: dict[int, tuple[int, set[int]]],
    invoiced: bool,
    waiting_error: Optional[str],
) -> tuple[str, Optional[str]]:
    """What the worker's steps left of a sell in `recheck` did not settle itself."""
    bonus_id = row.id if row.kind == BONUS else generated.get(row.id)
    if row.review_reason is not None:
        purchase = db.get(SellInCompra, row.id) if row.kind == PURCHASE else None
        changed = (bonus_id, order.id) in result.distintas
        if purchase is not None and row.review_reason == COLLECTED:
            picked = facturas_elegidas.de_linea(db, purchase.tactical_id, purchase.tactical_linea)
            stored = db.query(SellInCompraItem.item_id, SellInCompraItem.cantidad).filter(
                SellInCompraItem.compra_id == purchase.id
            )
            changed = sorted(tacticals._facturado(db, order.id, picked)) != sorted((i, q) for i, q in stored)
        if row.review_reason == COLLECTED and not changed:
            return APPLIES, None
        return REVIEW, "la corrección cambia lo que ya se cobró" if row.review_reason == COLLECTED else None
    if row.kind == WAITING_TOTAL:
        return WAITING, waiting_error
    if row.kind == PURCHASE:  # it was waiting for the invoice that is here now
        return _applied(set(), db.get(SellInCompra, row.id).estado == aprobacion.ACTIVA)
    if row.kind == GENERATED or row.amount is not None:
        purchase_id = next(i for i, b in generated.items() if b == bonus_id)
        return _applied(had.get(bonus_id, (0, set()))[1] - _items(db, purchase_id), True)
    if db.get(SellInBonoMarca, row.id).estado != aprobacion.ACTIVA:
        return PENDING_APPROVAL, None
    if not invoiced or (row.id, order.id) in result.fallidas:
        return WAITING, result.fallidas.get((row.id, order.id))
    return VOIDED, "Ningún producto de la factura lo recibe, o su tope ya se usó en otros pedidos"


def _brand_bonuses_gone(
    db: Session, order_id: int, was_paused: set[tuple[str, int]], generated: set[int]
) -> list[OrderSellIn]:
    """What brand bonuses gave the operation before the correction and do not any more: the bonus itself stays."""
    ids = {i for kind, i in was_paused if kind == GENERATED} - generated
    rows = db.query(SellInCompra).filter(SellInCompra.id.in_(ids or {-1}), SellInCompra.bono_pedido_id == order_id)
    return [
        OrderSellIn(
            kind=GENERATED,
            id=c.id,
            description=c.descripcion or "Bono de marca",
            mode="monto_total",
            value=c.monto_total,
            amount=c.monto_total,
            currency=c.moneda,
            check=VOIDED,
            check_reason="El bono ya no alcanza a este pedido",
        )
        for c in rows.order_by(SellInCompra.id)
    ]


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
    """The purchases that also cover another operation not cancelled (one being corrected keeps its own)."""
    if not purchase_ids:
        return set()
    return {
        i
        for (i,) in db.query(SellInCompraPedido.compra_id)
        .join(PedidoCompra, PedidoCompra.id == SellInCompraPedido.pedido_compra_id)
        .filter(
            SellInCompraPedido.compra_id.in_(purchase_ids),
            PedidoCompra.id != order_id,
            PedidoCompra.estado != "cancelado",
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
