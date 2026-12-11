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
from datetime import UTC, date, datetime, time, timedelta
from contextlib import contextmanager
from typing import Any, Callable, ContextManager, Iterator, Optional, Tuple

from sqlalchemy import text

from app.core import database
from app.core.config import settings
from app.services.odoo import cumpleanos
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

HANDLER_NAME = cumpleanos.JOB
# A run repeats while new requests arrived during its Odoo calls (the runtime clears `requested` after the run, so a
# change made meanwhile would otherwise wait for tomorrow's slot); bounded so a flood of edits cannot pin the worker.
MAX_VUELTAS = 3
# Session advisory lock: one run at a time across workers sharing the operator key, so a second worker cannot sweep a
# series another one is still linking (next free key of the 84_217_xxx family; 006 is ml_hay_mejores).
RUN_LOCK_KEY = 84_217_007


@contextmanager
def _bloqueo_pg() -> Iterator[bool]:
    """Yields whether this run got the lock. The lock's session keeps its connection (one open transaction, so PgBouncer
    keeps it on one server connection) until the unlock, on that same connection, before it goes back to the pool. It
    waits through the Odoo calls, so the pool's 120 s idle-in-transaction kill is turned off for that transaction only:
    a kill would drop the lock mid-run. Not Postgres (SQLite unit tests): no other process to exclude."""
    with database.get_background_db() as db:
        if db.get_bind().dialect.name != "postgresql":
            yield True
            return
        db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        tomado = bool(db.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK_KEY}).scalar())
        try:
            yield tomado
        finally:
            if tomado:
                db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK_KEY})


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
        pedidos: Optional[Callable[[Any], int]] = None,
        personas: Optional[Callable[[Any], list]] = None,
        sincronizar: Optional[Callable[[list, date], dict[str, int]]] = None,
        session_factory: Optional[Callable[[], Any]] = None,
        hoy: Optional[Callable[[], date]] = None,
        bloqueo: Optional[Callable[[], ContextManager[bool]]] = None,
    ) -> None:
        self._pedidos = pedidos or cumpleanos.pedidos
        self._personas = personas or cumpleanos.personas
        self._sincronizar = sincronizar or cumpleanos.sincronizar
        self._session_factory = session_factory or database.get_background_db
        self._hoy = hoy or (lambda: datetime.now(ARGENTINA_TZ).date())
        self._bloqueo = bloqueo or _bloqueo_pg

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.ODOO_SISTEMA_UID or not settings.ODOO_SISTEMA_KEY:
            return JobResult(success=True, detail={"skipped": "odoo_sistema_not_configured"})
        with self._bloqueo() as tomado:
            if not tomado:
                # Reported as a failure so the runtime keeps `requested`: a request that reached the holder after its
                # last counter check is picked up by the next pass instead of tomorrow's slot.
                logger.info("%s: another run holds the lock, skipped", HANDLER_NAME)
                return JobResult(success=False, detail={"skipped": "locked"}, error="locked")
            return self._run(ctx)

    def _run(self, ctx: WorkerContext) -> JobResult:
        try:
            resumen: dict[str, int] = {}
            for vuelta in range(MAX_VUELTAS):
                if vuelta and datetime.now(UTC) >= ctx.deadline:
                    # Out of time with requests still arriving: failing keeps `requested` for the next pass.
                    return JobResult(success=False, detail=resumen, error="deadline")
                # The files are read in one short session; the Odoo calls run after it is closed, so a slow Odoo
                # never holds a pooled connection idle in a transaction. The request counter is read before the files.
                with self._session_factory() as db:
                    antes = self._pedidos(db)
                    gente = self._personas(db)
                for clave, cantidad in self._sincronizar(gente, self._hoy()).items():
                    resumen[clave] = resumen.get(clave, 0) + cantidad
                with self._session_factory() as db:
                    if self._pedidos(db) == antes:
                        break
            else:
                # Still changing after the last round: failing keeps the runtime's `requested` flag, so the next
                # pass picks the latest changes up instead of waiting for tomorrow's slot.
                return JobResult(success=False, detail=resumen, error="requests kept arriving")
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
