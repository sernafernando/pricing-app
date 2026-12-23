"""`tienda_nube.vinculaciones` (tn-vinculaciones S1): every hour, read GBP's TN links (`scriptTiendaNubeItems`) and
import them into `tn_vinculos_variante`, recomputing each variant's state.

Schedule-only. The GBP read (no database session open) is bounded by its own SOAP timeout; then one short
`get_background_db()` transaction applies the whole import, so readers never see half of it. A failed or empty read
writes nothing and the next hour retries.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, time, timedelta

from app.core.database import get_background_db
from app.services.tn_vinculaciones.gbp import ErrorLecturaGbp, leer_relaciones_gbp
from app.services.tn_vinculaciones.importar import ImportEnCurso, importar_desde_gbp
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

# Under this much time left before `ctx.deadline`, the GBP read is not worth starting.
MIN_SEGUNDOS = 5


class TnVinculacionesHandler:
    """`JobHandler` for `tienda_nube.vinculaciones`."""

    name = "tienda_nube.vinculaciones"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(hours=1)
    run_at_local: time | None = None
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})
        if (ctx.deadline - datetime.now(UTC)).total_seconds() < MIN_SEGUNDOS:
            return JobResult(success=True, detail={"skipped": "deadline"})
        try:
            relaciones = asyncio.run(leer_relaciones_gbp())
        except ErrorLecturaGbp as exc:
            logger.warning("tienda_nube.vinculaciones: GBP read failed, nothing written: %s", exc)
            return JobResult(success=False, error=str(exc))
        if not relaciones:
            return JobResult(success=False, error="GBP no devolvió vínculos de Tienda Nube; no se modificó nada")
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})

        with get_background_db() as db:
            try:
                resumen = importar_desde_gbp(db, relaciones)
            except ImportEnCurso:
                # Another import (a "Releer GBP") is writing the same links right now: nothing to do this hour.
                db.rollback()
                return JobResult(success=True, detail={"skipped": "import_en_curso"})
            db.commit()
        logger.info("tienda_nube.vinculaciones: %s", resumen.detalle())
        return JobResult(success=True, detail=resumen.detalle())


handler = TnVinculacionesHandler()
