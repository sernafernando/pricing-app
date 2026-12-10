"""`odoo.cumpleanos` (L-cumple, handoffs/odoo-setup-tarea.md): keeps the birthday events in Odoo in step with the
employee files, as the Pricing system operator (`services/odoo/cumpleanos.py`).

Runs every day at 03:25 Argentina time as the full reconcile (files loaded by the Excel import, a series running
out), and on request the same day when a file is created, edited (name, birth date, state) or deactivated
(`routers/rrhh_empleados.py` -> `cumpleanos.notificar`: the runtime's `requested` flag plus `worker_jobs`).
Each run is the same idempotent reconcile. Unset
`ODOO_SISTEMA_UID`/`ODOO_SISTEMA_KEY` = nothing runs. Errors are reported by type and Odoo operation only, never a
message, a name or the key.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Optional, Tuple

from app.core import database
from app.core.config import settings
from app.services.odoo import cumpleanos
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

HANDLER_NAME = cumpleanos.JOB


class OdooCumpleanosHandler:
    """`JobHandler` for `odoo.cumpleanos`."""

    name = HANDLER_NAME
    # No channel of its own: a legajo change marks the job `requested` (cumpleanos.notificar) and wakes the worker on
    # `worker_jobs`, so it runs the same day even after the daily slot.
    channels: Tuple[str, ...] = ()
    interval: Optional[timedelta] = None
    run_at_local: Optional[time] = time(3, 25)

    def __init__(
        self,
        *,
        personas: Optional[Callable[[Any], list]] = None,
        sincronizar: Optional[Callable[[list, date], dict[str, int]]] = None,
        session_factory: Optional[Callable[[], Any]] = None,
        hoy: Optional[Callable[[], date]] = None,
    ) -> None:
        self._personas = personas or cumpleanos.personas
        self._sincronizar = sincronizar or cumpleanos.sincronizar
        self._session_factory = session_factory or database.get_background_db
        self._hoy = hoy or (lambda: datetime.now(ARGENTINA_TZ).date())

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.ODOO_SISTEMA_UID or not settings.ODOO_SISTEMA_KEY:
            return JobResult(success=True, detail={"skipped": "odoo_sistema_not_configured"})
        try:
            # The files are read in one short session; the Odoo calls run after it is closed, so a slow Odoo never
            # holds a pooled connection idle in a transaction.
            with self._session_factory() as db:
                gente = self._personas(db)
            resumen = self._sincronizar(gente, self._hoy())
        except OdooError as exc:
            logger.warning("%s: Odoo failed: %s %s", HANDLER_NAME, type(exc).__name__, exc.operacion)
            return JobResult(success=False, error=f"{type(exc).__name__}: {exc.operacion}")
        except cumpleanos.SistemaNoConfigurado:
            return JobResult(success=True, detail={"skipped": "odoo_sistema_not_configured"})
        except OdooNoConfigurado as exc:
            # Odoo off, or the "Cumpleaños" tag missing (addon not upgraded): retried on the next wake-up.
            logger.warning("%s: %s", HANDLER_NAME, exc)
            return JobResult(success=False, error="OdooNoConfigurado")
        return JobResult(success=True, detail=resumen)


odoo_cumpleanos = OdooCumpleanosHandler()
