"""`preparacion.copias_etiquetas`: every night at 04:10 (Argentina) deletes the copies of printed ML labels older than the
days set in Config Operaciones → Tamaños de bulto (`preparacion_etiquetas_config.dias_copia`)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta

from app.core.database import get_background_db
from app.services.preparacion_etiquetas import copias
from app.services.preparacion_etiquetas.envios import cargar_config
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)


class PreparacionCopiasHandler:
    """`JobHandler` for `preparacion.copias_etiquetas`."""

    name = "preparacion.copias_etiquetas"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = None
    run_at_local: time | None = time(4, 10)

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})
        with get_background_db() as db:
            borradas = copias.borrar_vencidas(db, datetime.now(UTC), cargar_config(db).dias_copia)
        logger.info("preparacion.copias_etiquetas: %d copies deleted", borradas)
        return JobResult(success=True, detail={"borradas": borradas})


handler = PreparacionCopiasHandler()
