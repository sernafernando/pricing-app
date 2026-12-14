"""What was already received on an OC line, and the quantity floor it sets.

Owner rule (Compras, 14/12): a line whose quantity was lowered in GBP takes the new quantity, but never less than
what was already received, so the depósito balance (pod_qty - confirmed - ingresos) never goes negative. Received
= ``pod_confirmedqty`` (receipts made in GBP) + what Pricing received on that OC line: the larger of the control
ingresos and the partial receipts saved in Depósito ("Guardar esta recepción", arribo progress). Both count the same
goods (arribo first, control later), so they are not added. Pricing never writes back to GBP, so GBP's confirmed and
Pricing's receipts never overlap.

Both writers lock the OC's pedidos (``bloquear_pedidos_de_oc``, the row receipt entry locks) BEFORE reading what was
received and keep the lock until they commit, so a receipt saved meanwhile is either read or waits.

ONE helper for both writers of ``tb_purchase_order_detail``: the "Actualizar OC" button
(``oc_mirror_sync_service``) and the cron ``sync_purchase_orders_all``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc

PodKey = tuple[int, int, int, int]  # (comp_id, bra_id, poh_id, pod_id)
# How long a writer waits for a pedido another transaction holds (a receipt in Depósito) before giving up.
LOCK_TIMEOUT = "30s"


def _dec(value: Any) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal("0")


def bloquear_pedidos_de_ocs(db: Session, triples: Iterable[tuple[int, int, int]]) -> list[int]:
    """Lock (SELECT ... FOR UPDATE) every pedido linked to any of the OCs, once and in id order, so two writers over
    shared OCs cannot deadlock; held until the caller commits.

    Waits at most ``LOCK_TIMEOUT`` (Postgres raises OperationalError past it, the caller rolls back)."""
    vinculados: set[int] = set()
    for comp_id, bra_id, poh_id in {(int(c), int(b), int(p)) for c, b, p in triples}:
        vinculados |= {
            int(r[0])
            for r in db.query(PedidoCompraOc.pedido_id)
            .filter(
                PedidoCompraOc.oc_comp_id == comp_id,
                PedidoCompraOc.oc_bra_id == bra_id,
                PedidoCompraOc.oc_poh_id == poh_id,
            )
            .all()
        }
        vinculados |= {
            int(r[0])
            for r in db.query(PedidoCompra.id)
            .filter(
                PedidoCompra.oc_comp_id == comp_id,
                PedidoCompra.oc_bra_id == bra_id,
                PedidoCompra.oc_poh_id == poh_id,
            )
            .all()
        }
    if not vinculados:
        return []
    ids = sorted(vinculados)
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    db.query(PedidoCompra.id).filter(PedidoCompra.id.in_(ids)).order_by(PedidoCompra.id).with_for_update().all()
    return ids


def bloquear_pedidos_de_oc(db: Session, comp_id: int, bra_id: int, poh_id: int) -> list[int]:
    """``bloquear_pedidos_de_ocs`` for one OC (the cron locks OC by OC, committing each)."""
    return bloquear_pedidos_de_ocs(db, [(comp_id, bra_id, poh_id)])


def _sumas_por_pod(db: Session, model: type, cantidad: Any, keys: set[tuple[int, int, int]]) -> dict[PodKey, Decimal]:
    rows = (
        db.query(model.oc_comp_id, model.oc_bra_id, model.oc_poh_id, model.pod_id, func.sum(cantidad))
        .filter(model.pod_id.isnot(None), model.oc_poh_id.in_(sorted({p for _, _, p in keys})))
        .group_by(model.oc_comp_id, model.oc_bra_id, model.oc_poh_id, model.pod_id)
        .all()
    )
    out: dict[PodKey, Decimal] = {}
    for comp_id, bra_id, poh_id, pod_id, total in rows:
        if comp_id is None or bra_id is None or poh_id is None:
            continue
        if (int(comp_id), int(bra_id), int(poh_id)) in keys:
            out[(int(comp_id), int(bra_id), int(poh_id), int(pod_id))] = _dec(total)
    return out


def recibido_en_pricing_por_pod(db: Session, poh_keys: Iterable[tuple[int, int, int]]) -> dict[PodKey, Decimal]:
    """Units Pricing received per OC line: max(control ingresos, partial receipts saved in Depósito)."""
    keys = {(int(c), int(b), int(p)) for c, b, p in poh_keys}
    if not keys:
        return {}
    ingresos = _sumas_por_pod(db, PedidoCompraIngreso, PedidoCompraIngreso.cantidad_recibida, keys)
    arribos = _sumas_por_pod(db, PedidoCompraArriboProgreso, PedidoCompraArriboProgreso.cantidad, keys)
    return {
        k: max(ingresos.get(k, Decimal("0")), arribos.get(k, Decimal("0"))) for k in ingresos.keys() | arribos.keys()
    }


def recibido(confirmed: Any, en_pricing: Decimal) -> Decimal:
    """Received on a line: confirmed in GBP plus received in Pricing."""
    return _dec(confirmed) + en_pricing


def cantidad_con_piso(gbp_qty: Any, confirmed: Any, en_pricing: Decimal) -> Any:
    """The quantity to store: GBP's, but never below what was received. ``None`` from GBP stays ``None``."""
    if gbp_qty is None:
        return None
    piso = recibido(confirmed, en_pricing)
    qty = _dec(gbp_qty)
    return piso if qty < piso else gbp_qty
