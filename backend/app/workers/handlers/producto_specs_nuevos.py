"""`producto_specs.nuevos`: the specs of notebooks just created in the ERP, without waiting for the nightly pre-load
(abm-variantes, owner's rule 9). No cron.

Every 10 minutes: the notebooks that have a code and no specs row yet, normally none. A new variant takes its base's
specs right there, and a base that arrives after its variants reaches them. A PC still waits for the night, when its
combo is complete.
"""

from __future__ import annotations

import logging
from datetime import time, timedelta

from app.core.database import get_background_db
from app.services.producto_specs import store
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

# More than a day of new notebooks; the rest goes in the next run.
MAX_POR_PASADA = 200


class ProductoSpecsNuevosHandler:
    """`JobHandler` for `producto_specs.nuevos`."""

    name = "producto_specs.nuevos"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=10)
    run_at_local: time | None = None

    def run(self, ctx: WorkerContext) -> JobResult:
        try:
            with get_background_db() as db:
                ids = store.nuevas(db)[:MAX_POR_PASADA]
                if not ids:
                    return JobResult(success=True, detail={"creados": 0})
                counts = store.precargar(db, ids)
                db.commit()
        except Exception as exc:  # logged and retried on the next interval; nothing was written
            logger.exception("producto_specs.nuevos failed")
            return JobResult(success=False, detail={}, error=f"{type(exc).__name__}: {exc}")
        logger.info("producto_specs.nuevos: %s", counts)
        return JobResult(success=True, detail=counts)


nuevos = ProductoSpecsNuevosHandler()
