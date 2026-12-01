"""Stored markups follow costo SI (sell-in-costo-si T3 PR 4; owner L15: "se tienen que recalcular todos los costos
posteriores"; D4: "el precio de una venta no se toca, ni de las publicaciones").

When a product's costo SI history changes, its stored markups (`productos_pricing.markup_*`) and those of the combos
that contain it are rewritten over the current costo SI, from the stored prices; no price is ever written. Inline, not
queued (orchestrator OK): at most one `productos_pricing` row per product, idempotent. A markup that cannot be
recomputed is logged and skipped, so a pricing gap never rolls back the costo SI recompute.

One price DOES follow: Web Transferencia (web-transf-congruente L1: "si cambia el markup de clásica también se tiene
que re calcular"). After the markups, the same products' web prices are recomputed as live Clásica markup + n
(`app.services.web_transferencia`), only for products whose switch is on; a product it cannot price is skipped,
and a failing web recompute is rolled back alone and queued for the worker, never blocking the costo SI pass.
"""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy.orm import Session

from app.services.costo_si import lote
from app.services.costo_si.despues import registrar
from app.services.recalcular_markups_service import recalcular_markups_guardados
from app.services.web_transferencia import MOTIVO_COSTO_SI, bloquear_filas, invalidar_firma, recalcular_precios_web

logger = logging.getLogger(__name__)


def recalcular_markups(db: Session, item_id: int, desde: date) -> None:
    """`desde` does not matter: stored markups are figures over the CURRENT cost, so recomputing is idempotent."""
    item_ids = [item_id, *lote.combos_con(db, [item_id]).get(item_id, [])]
    bloquear_filas(db, item_ids)  # item-ordered locks before the markups change (no deadlock with the web worker)
    recalcular_markups_guardados(db, item_ids)
    # The web recompute never blocks the costo SI pass (#2420 review): run in its own savepoint; if it fails, it is
    # rolled back alone, logged, and queued for the worker's next full pass.
    try:
        with db.begin_nested():
            recalcular_precios_web(db, item_ids, MOTIVO_COSTO_SI)
    except Exception:  # noqa: BLE001 -- logged with its traceback and requeued
        logger.exception(
            "costo_si pricing: web transferencia of items %s not recomputed; queued for the worker", item_ids
        )
        invalidar_firma(db)


registrar("pricing", recalcular_markups)
