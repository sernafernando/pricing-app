"""`odoo.productos`: keeps the Odoo products equal to Pricing's (odoo-roadmap track C, P3).

Every 30 minutes, once the first full load (`python -m app.scripts.odoo_productos --aplicar`) has turned it on; until
then it does nothing. The work, the locking and the rules are in `services/odoo/productos.py`. A run stopped by its
deadline goes on in the next one. Any product Odoo refused makes the job a failure, so it shows in `worker_jobs`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Optional

from app.core.database import get_background_db
from app.services.combos.componentes import CombosNoSincronizados
from app.services.odoo import productos
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.odoo_sync import _descripcion_error

logger = logging.getLogger(__name__)


class OdooProductosHandler:
    """`JobHandler` for `odoo.productos`."""

    name = "odoo.productos"
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=30)
    run_at_local: Optional[time] = None

    def run(self, ctx: WorkerContext) -> JobResult:
        with get_background_db() as db:
            if not productos.activa(db):
                return JobResult(success=True, detail={"skipped": "first load not done"})
        try:
            resumen = productos.ejecutar(
                aplicar=True, seguir=lambda: datetime.now(UTC) < ctx.deadline and not ctx.stop_requested()
            )
        except productos.OtraCorridaEnCurso:
            return JobResult(success=True, detail={"skipped": "locked"})
        except productos.Interrumpida as exc:
            logger.warning("%s: stopped: %s", self.name, exc)
            return JobResult(success=False, detail=exc.resumen.contadores(), error=str(exc))
        except OdooError as exc:
            logger.warning("%s: %s", self.name, _descripcion_error(exc))
            return JobResult(success=False, error=_descripcion_error(exc))
        except (OdooNoConfigurado, CombosNoSincronizados, productos.CambioSospechoso) as exc:
            logger.warning("%s: %s", self.name, exc)
            return JobResult(success=False, error=str(exc))
        error = f"{resumen.fallidos} products refused by Odoo" if resumen.fallidos else None
        return JobResult(success=error is None, detail=resumen.contadores(), error=error)


handler = OdooProductosHandler()
