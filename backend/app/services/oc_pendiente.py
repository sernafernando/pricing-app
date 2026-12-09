"""D3d (Daniela: "Marcar en verde las reposiciones que tienen orden de compra abierta, separadas del stock disponible
(así saber si es algo que va a ingresar)"): the units of each product still pending on open purchase orders."""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.purchase_order_detail import PurchaseOrderDetail

logger = logging.getLogger(__name__)

_D = PurchaseOrderDetail
_PENDIENTE = func.sum(_D.pod_qty - func.coalesce(_D.pod_confirmedqty, 0))


def oc_pendiente_por_item(db: Session, item_ids: Iterable[int]) -> dict[int, Decimal]:
    """Units still pending per product on open purchase-order lines (not processed in GBP), as Compras reads one line:
    ordered minus confirmed. Only products with something pending; a failed read answers nothing (the mark is an
    ornament, the list still answers)."""
    items = sorted({int(i) for i in item_ids if i is not None})
    if not items:
        return {}
    try:
        with db.begin_nested():  # a failed read must not abort the caller's transaction
            filas = db.execute(
                select(_D.item_id, _PENDIENTE)
                .where(_D.item_id.in_(items), or_(_D.pod_isprocessed.is_(None), _D.pod_isprocessed.is_(False)))
                .group_by(_D.item_id)
                .having(_PENDIENTE > 0)
            ).all()
    except SQLAlchemyError as exc:  # FAIL-OPEN like the PxQ badge: the list answers without the mark
        logger.warning("OC pendiente no disponible: %s", exc)
        return {}
    return {item: Decimal(str(pendiente)) for item, pendiente in filas}
