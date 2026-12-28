"""`ventas_fuera.envios`: ties the recent ventas por fuera that charge no shipping to their manual shipment, with its real
cost (`app.services.ventas_fuera_pdf.envios_vinculados`). Every 10 minutes, no cron.

Only the last days and what is already tied; the past is filled by `app/scripts/vincular_envios_ventas_fuera.py`. It
does nothing until the por fuera sales come from GBP (`vigencia.gbp_desde`): a PDF operation has no order to tie."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Callable

from app.core.database import get_background_db
from app.services.ventas_fuera_gbp import vigencia
from app.services.ventas_fuera_pdf import envios_vinculados
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

MIN_SEGUNDOS = 5


def _hoy() -> date:
    """Today in Argentina: the server's clock runs in UTC."""
    return datetime.now(ARGENTINA_TZ).date()


class VentasFueraEnviosHandler:
    """`JobHandler` for `ventas_fuera.envios`."""

    name = "ventas_fuera.envios"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=10)
    run_at_local: time | None = None

    def __init__(self, hoy: Callable[[], date] = _hoy) -> None:
        self._hoy = hoy

    def run(self, ctx: WorkerContext) -> JobResult:
        if (ctx.deadline - datetime.now(UTC)).total_seconds() < MIN_SEGUNDOS:
            return JobResult(success=True, detail={"skipped": "deadline"})
        with get_background_db() as db:
            if vigencia.gbp_desde(db) is None:
                return JobResult(success=True, detail={"skipped": "sin_aplicar"})
            plan = envios_vinculados.sincronizar(db, self._hoy())
        detail = {"facturas": len(plan.facturas), "cambios": len(plan.cambios)}
        if plan.cambios:
            logger.info("ventas_fuera.envios: %s", detail)
        return JobResult(success=True, detail=detail)


envios = VentasFueraEnviosHandler()
