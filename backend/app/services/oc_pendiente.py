"""D3d (Daniela: "Marcar en verde las reposiciones que tienen orden de compra abierta, separadas del stock disponible
(así saber si es algo que va a ingresar)"): the units of each product still pending on open purchase orders.

A line's pending units subtract what was already received, as the rest of Compras reads it (``app.services.oc_recibido``):
GBP's confirmed quantity plus what Pricing received on that line, the larger of the control ingresos and the partial
receipts saved in Depósito. Pricing never writes receipts back to GBP, so without Pricing's receipts an OC received in
Depósito stayed pending until someone closed it in GBP (Ale, 22/12: "Ya estan recibidas pero sigue figurando 290u en
OC"). Each line counts at least 0: a line received over its quantity (a sobrante) does not lower another line."""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.purchase_order_detail import PurchaseOrderDetail

logger = logging.getLogger(__name__)

_D = PurchaseOrderDetail
_ABIERTA = or_(_D.pod_isprocessed.is_(None), _D.pod_isprocessed.is_(False))


def _recibido_por_linea(model: type, cantidad: Any, items: list[int]) -> Any:
    """Units Pricing received per OC line of the open lines of ``items`` (one row per line)."""
    lineas = select(_D.pod_id).where(_D.item_id.in_(items), _ABIERTA)
    return (
        select(
            model.oc_comp_id.label("comp_id"),
            model.oc_bra_id.label("bra_id"),
            model.oc_poh_id.label("poh_id"),
            model.pod_id.label("pod_id"),
            func.sum(cantidad).label("cantidad"),
        )
        .where(model.pod_id.in_(lineas))
        .group_by(model.oc_comp_id, model.oc_bra_id, model.oc_poh_id, model.pod_id)
        .subquery()
    )


def _de_la_linea(sub: Any) -> Any:
    return and_(
        sub.c.comp_id == _D.comp_id, sub.c.bra_id == _D.bra_id, sub.c.poh_id == _D.poh_id, sub.c.pod_id == _D.pod_id
    )


def _mayor(a: Any, b: Any) -> Any:
    return case((a >= b, a), else_=b)  # GREATEST in Postgres, MAX(a, b) in SQLite: one spelling for both


def oc_pendiente_por_item(db: Session, item_ids: Iterable[int]) -> dict[int, Decimal]:
    """Units still pending per product on open purchase-order lines (not processed in GBP): per line, ordered minus
    received (GBP confirmed + Pricing's receipts), never below 0. Only products with something pending; a failed read
    answers nothing (the mark is an ornament, the list still answers)."""
    items = sorted({int(i) for i in item_ids if i is not None})
    if not items:
        return {}
    ingresos = _recibido_por_linea(PedidoCompraIngreso, PedidoCompraIngreso.cantidad_recibida, items)
    arribos = _recibido_por_linea(PedidoCompraArriboProgreso, PedidoCompraArriboProgreso.cantidad, items)
    en_pricing = _mayor(func.coalesce(ingresos.c.cantidad, 0), func.coalesce(arribos.c.cantidad, 0))
    resto = _D.pod_qty - func.coalesce(_D.pod_confirmedqty, 0) - en_pricing
    pendiente = func.sum(case((resto > 0, resto), else_=0))
    try:
        with db.begin_nested():  # a failed read must not abort the caller's transaction
            filas = db.execute(
                select(_D.item_id, pendiente)
                .select_from(_D)
                .outerjoin(ingresos, _de_la_linea(ingresos))
                .outerjoin(arribos, _de_la_linea(arribos))
                .where(_D.item_id.in_(items), _ABIERTA)
                .group_by(_D.item_id)
                .having(pendiente > 0)
            ).all()
    except SQLAlchemyError as exc:  # FAIL-OPEN like the PxQ badge: the list answers without the mark
        logger.warning("OC pendiente no disponible: %s", exc)
        return {}
    return {item: Decimal(str(total)) for item, total in filas}
