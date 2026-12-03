"""`ventas_fuera.gbp_vivo` (live-GBP study §10 slice 3): ventas por fuera loaded live from the GBP mirror into
`ventas_fuera_operaciones` (origen 'gbp', `app.services.ventas_fuera_gbp.operaciones`). No cron.

Schedule-only (`channels=()`), every 5 minutes, like the GBP syncs that feed the mirror. A run re-reads the documents
of the last `VENTANA_DIAS` days (never before `VIVO_DESDE`) and writes them in ONE short `get_background_db()`
transaction: readers never see a half-written document. Older dates are loaded by
`app/scripts/cargar_ventas_fuera_gbp.py` (backfill). A document flagged as gone from GBP loses its operation whatever
its date.

Gated by `VENTAS_FUERA_GBP_VIVO_ENABLED` (default ON): off only to roll the backfill back, else the next run would
load the GBP operations again.
"""

from __future__ import annotations

import logging
from datetime import date, time, timedelta
from typing import Callable

from app.core.config import settings
from app.core.database import get_background_db
from app.services.ventas_fuera_gbp import operaciones
from app.services.ventas_fuera_gbp.vigencia import VIVO_DESDE
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

# The guid sync re-reads GBP headers of the last 7 days every 10 minutes; the line sync is insert-only.
VENTANA_DIAS = 7


class VentasFueraGbpVivoHandler:
    """`JobHandler` for `ventas_fuera.gbp_vivo`."""

    name = "ventas_fuera.gbp_vivo"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=5)
    run_at_local: time | None = None

    def __init__(self, hoy: Callable[[], date] = date.today) -> None:
        self._hoy = hoy

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.VENTAS_FUERA_GBP_VIVO_ENABLED:
            # Not a success on purpose (as `ml_publications.disabled_outcome`, not imported: the sales worker must not
            # load the ML handlers): it stays due and runs on the next pass once turned back on.
            return JobResult(success=False, detail={"disabled": True})
        hasta = self._hoy()
        desde = max(VIVO_DESDE, hasta - timedelta(days=VENTANA_DIAS))
        with get_background_db() as db:
            plan = operaciones.planificar(db, desde, hasta)
            resultado = operaciones.aplicar(db, plan, desde, hasta)
        detail = {
            "desde": desde.isoformat(),
            "hasta": hasta.isoformat(),
            "creadas": resultado.creadas,
            "actualizadas": resultado.actualizadas,
            "quitadas": resultado.quitadas,
            "excluidos": len(plan.excluidos),
            "posibles_dobles": len(plan.posibles_dobles),
        }
        if resultado.creadas or resultado.actualizadas or resultado.quitadas:
            logger.info("ventas_fuera.gbp_vivo: %s", detail)
        return JobResult(success=True, detail=detail)


vivo = VentasFueraGbpVivoHandler()
