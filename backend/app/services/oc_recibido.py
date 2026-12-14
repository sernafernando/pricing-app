"""What was already received on an OC line, and the quantity floor it sets.

Owner rule (Compras, 14/12): a line whose quantity was lowered in GBP takes the new quantity, but never less than
what was already received, so the depósito balance (pod_qty - confirmed - ingresos) never goes negative. Received
= ``pod_confirmedqty`` (receipts made in GBP) + the ingresos loaded in Pricing for that OC line; Pricing ingresos
never write back to GBP, so the two never overlap.

ONE helper for both writers of ``tb_purchase_order_detail``: the "Actualizar OC" button
(``oc_mirror_sync_service``) and the cron ``sync_purchase_orders_all``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.pedido_compra_ingresos import PedidoCompraIngreso

PodKey = tuple[int, int, int, int]  # (comp_id, bra_id, poh_id, pod_id)


def _dec(value: Any) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal("0")


def ingresos_por_pod(db: Session, poh_keys: Iterable[tuple[int, int, int]]) -> dict[PodKey, Decimal]:
    """Units loaded as ingresos in Pricing per OC line, for the given OCs (comp_id, bra_id, poh_id)."""
    keys = {(int(c), int(b), int(p)) for c, b, p in poh_keys}
    if not keys:
        return {}
    i = PedidoCompraIngreso
    rows = (
        db.query(i.oc_comp_id, i.oc_bra_id, i.oc_poh_id, i.pod_id, func.sum(i.cantidad_recibida))
        .filter(i.pod_id.isnot(None), i.oc_poh_id.in_(sorted({p for _, _, p in keys})))
        .group_by(i.oc_comp_id, i.oc_bra_id, i.oc_poh_id, i.pod_id)
        .all()
    )
    out: dict[PodKey, Decimal] = {}
    for comp_id, bra_id, poh_id, pod_id, total in rows:
        if (int(comp_id), int(bra_id), int(poh_id)) in keys:
            out[(int(comp_id), int(bra_id), int(poh_id), int(pod_id))] = _dec(total)
    return out


def recibido(confirmed: Any, ingresos: Decimal) -> Decimal:
    """Received on a line: confirmed in GBP plus loaded in Pricing."""
    return _dec(confirmed) + ingresos


def cantidad_con_piso(gbp_qty: Any, confirmed: Any, ingresos: Decimal) -> Any:
    """The quantity to store: GBP's, but never below what was received. ``None`` from GBP stays ``None``."""
    if gbp_qty is None:
        return None
    piso = recibido(confirmed, ingresos)
    qty = _dec(gbp_qty)
    return piso if qty < piso else gbp_qty
