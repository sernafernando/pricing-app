"""What was already received on an OC line, and the sobrante a lowered quantity leaves (Compras, owner 15/12).

Owner rule: "Se da la posibilidad de sumar las unidades no de bajarlas" / "Si bajan las unidades de la oc te van a
sobrar 3 unidades por ejemplo hay que marcarlas como sobrantes, pero que depósito no las pueda borrar". A line always
takes GBP's quantity; when that is below what was already received, the excess is recorded as SOBRANTE on the line
(``pedido_compra_sobrantes``), so receipts stay linked and the deposit balance (quantity - received + sobrante) never
goes negative. Receipts and the control are never touched.

Received = ``pod_confirmedqty`` (receipts made in GBP) + what Pricing received on that OC line: the larger of the
control ingresos and the partial receipts saved in Depósito ("Guardar esta recepción", arribo progress). Both count the
same goods (arribo first, control later), so they are not added. Pricing never writes back to GBP, so GBP's confirmed
and Pricing's receipts never overlap.

Both writers lock the OC's pedidos (``bloquear_pedidos_de_oc``, the row receipt entry locks) BEFORE reading what was
received and keep the lock until they commit, so a receipt saved meanwhile is either read or waits.

ONE helper for both writers of ``tb_purchase_order_detail``: the "Actualizar OC" button
(``oc_mirror_sync_service``) and the cron ``sync_purchase_orders_all``. Only a line whose quantity changed gets its
sobrante recomputed, so a sobrante edited by hand stays until GBP changes that line again.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.pedido_compra_sobrante import PedidoCompraSobrante

PodKey = tuple[int, int, int, int]  # (comp_id, bra_id, poh_id, pod_id)
# How long a writer waits for a pedido another transaction holds (a receipt in Depósito) before giving up.
LOCK_TIMEOUT = "30s"

# Refreshing an OC of a controlled pedido, and editing or deleting sobrantes (owner, 15/12).
PERMISO_ACTUALIZAR_OC_CONTROLADA = "administracion.actualizar_oc_controlada"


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


_ESCALA = Decimal("0.000001")  # Numeric(18, 6), as the mirror and the sobrantes store quantities


def fmt(value: Any) -> Any:
    """JSON-safe, comparable form of a mirror value (numbers without trailing zeros)."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    try:
        # Stored as Numeric(18, 6), which Postgres rounds half up: compare GBP values the same way, or a longer one
        # differs on every run.
        return format(Decimal(str(value)).quantize(_ESCALA, rounding=ROUND_HALF_UP).normalize(), "f")
    except (InvalidOperation, ValueError):
        return str(value)


def sobrante(qty: Any, confirmed: Any, en_pricing: Decimal) -> Decimal:
    """Units received above the line's quantity (0 when none); a quantity GBP did not send counts as 0."""
    exceso = recibido(confirmed, en_pricing) - _dec(qty)
    return exceso if exceso > 0 else Decimal("0")


def fijar_sobrante(
    db: Session, key: PodKey, *, item_id: Any, cantidad: Decimal, usuario_id: int | None
) -> dict[str, Any] | None:
    """Leave the line's sobrante at ``cantidad`` (none when 0). Returns the audit change, or None when unchanged."""
    comp_id, bra_id, poh_id, pod_id = key
    fila = (
        db.query(PedidoCompraSobrante)
        .filter_by(oc_comp_id=comp_id, oc_bra_id=bra_id, oc_poh_id=poh_id, pod_id=pod_id)
        .one_or_none()
    )
    antes = _dec(fila.cantidad) if fila is not None else Decimal("0")
    if fmt(antes) == fmt(cantidad):
        return None
    if cantidad <= 0:
        db.delete(fila)
    elif fila is not None:
        fila.cantidad = cantidad
        fila.usuario_id = usuario_id
    else:
        db.add(
            PedidoCompraSobrante(
                oc_comp_id=comp_id,
                oc_bra_id=bra_id,
                oc_poh_id=poh_id,
                pod_id=pod_id,
                item_id=int(item_id) if item_id is not None else None,
                cantidad=cantidad,
                usuario_id=usuario_id,
            )
        )
    db.flush()
    return {
        "accion": "sobrante",
        "pod_id": int(pod_id),
        "item_id": int(item_id) if item_id is not None else None,
        "antes": {"sobrante": fmt(antes)},
        "despues": {"sobrante": fmt(cantidad)},
    }


def sobrantes_por_pod(db: Session, poh_keys: Iterable[tuple[int, int, int]]) -> dict[PodKey, Decimal]:
    """Sobrante per OC line of the given OCs."""
    keys = {(int(c), int(b), int(p)) for c, b, p in poh_keys}
    if not keys:
        return {}
    filas = db.query(PedidoCompraSobrante).filter(PedidoCompraSobrante.oc_poh_id.in_(sorted({p for _, _, p in keys})))
    return {
        (int(f.oc_comp_id), int(f.oc_bra_id), int(f.oc_poh_id), int(f.pod_id)): _dec(f.cantidad)
        for f in filas
        if (int(f.oc_comp_id), int(f.oc_bra_id), int(f.oc_poh_id)) in keys
    }
