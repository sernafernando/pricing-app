"""`web_transf.recalc`: Web Transferencia prices follow the dollar and the Setup Markups rounding/floor.

Owner (web-transf-congruente L2 Q1): "cada vez que cambia". Woken by `pg_notify('web_transf_recalc')` when the BNA
rate changes (`tipo_cambio_service.guardar_cotizacion_bna`) or the rounding/floor is saved in Setup Markups, and every
5 minutes as a safety pass. Each pass compares the shared inputs (dollar, rounding, floor, TN/varios constants) with
those of the last full recompute and, only when they differ, recomputes every product whose switch is on, in chunks
of 200 (one transaction each, rows locked; the signature is saved after the last one, so a failed pass is retried by
the next one). Idempotent: a
price that comes out equal is not written. The first pass after deploy is the initial recompute (owner L2 Q3:
"cambialos").
"""

from __future__ import annotations

import logging
from datetime import time, timedelta
from typing import Optional, Tuple

from app.core.database import get_background_db
from app.services import web_transferencia
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "web_transf.recalc"


class WebTransferenciaRecalcHandler:
    """`JobHandler` for `web_transf.recalc`."""

    name = HANDLER_NAME
    channels: Tuple[str, ...] = (web_transferencia.CANAL,)
    interval: Optional[timedelta] = timedelta(minutes=5)
    run_at_local: Optional[time] = None

    def run(self, ctx: WorkerContext) -> JobResult:
        try:
            with get_background_db() as db:
                resumen = web_transferencia.recalcular_si_cambio_global(db)  # commits chunk by chunk
        except Exception as exc:  # noqa: BLE001 -- any failure is reported; the next pass retries
            logger.warning("%s: recompute failed: %s", HANDLER_NAME, exc)
            return JobResult(success=False, error=f"{type(exc).__name__}: {exc}")
        if resumen is None:
            return JobResult(success=True, detail={"recalculado": False})
        return JobResult(
            success=True,
            detail={
                "recalculado": True,
                "lote_id": resumen.lote_id,
                "cambiados": len(resumen.cambiados),
                "sin_cambio": resumen.sin_cambio,
                "omitidos": len(resumen.omitidos),
            },
        )


web_transferencia_recalc = WebTransferenciaRecalcHandler()
