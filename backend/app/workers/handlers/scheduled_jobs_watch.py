"""`scheduled_jobs.watch`: tells the owner when the process that runs the scheduled jobs stops, and when it is back.

`pricing-worker-jobs` tells which job fails, but not that it is itself stopped. The main worker looks at its row every 5
minutes. A process that never ran is not installed on this server: nothing to tell.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any

from app.core.database import get_background_db
from app.models.worker_job_state import WorkerJobState
from app.services import wabot_client
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

NAME = "scheduled_jobs.watch"
WATCHED = "scheduled_jobs.run"
STOPPED_AFTER = timedelta(minutes=15)  # well over a deploy


def _read() -> tuple[datetime | None, dict[str, Any]]:
    """When the jobs process last worked, and this handler's own previous row."""
    with get_background_db() as db:
        last_run = db.query(WorkerJobState.last_run_at).filter(WorkerJobState.name == WATCHED).scalar()
        own = db.query(WorkerJobState.detail).filter(WorkerJobState.name == NAME).scalar()
    return last_run, own or {}


def _alert_owner(message: str) -> bool:
    outcome = wabot_client.send_to_owner(message)
    if outcome != "sent":
        logger.error("scheduled_jobs.watch: the owner could not be told (%s): %s", outcome, message)
    return outcome == "sent"


class ScheduledJobsWatch:
    """`JobHandler` for `scheduled_jobs.watch`."""

    name = NAME
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=5)
    run_at_local: time | None = None

    def __init__(
        self,
        *,
        read: Callable[[], tuple[datetime | None, dict[str, Any]]] = _read,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        alert: Callable[[str], bool] = _alert_owner,
    ) -> None:
        self._read, self._clock, self._alert = read, clock, alert

    def run(self, ctx: WorkerContext) -> JobResult:
        last_run, own = self._read()
        if last_run is None:
            return JobResult(success=True, detail={"installed": False})
        told = bool(((own.get("last_result") or {}).get("detail") or {}).get("told"))
        stopped = self._clock() - last_run > STOPPED_AFTER
        since = last_run.astimezone(ARGENTINA_TZ).strftime("%d/%m %H:%M")
        if stopped and not told:
            told = self._alert(
                f"⚠️ Pricing: las tareas programadas están frenadas desde el {since} (servicio pricing-worker-jobs)."
            )
        elif told and not stopped:
            told = not self._alert("✅ Pricing: las tareas programadas volvieron a correr.")
        return JobResult(
            success=not stopped,
            detail={"last_run": last_run.isoformat(), "told": told},
            error=f"pricing-worker-jobs has not run since {since}" if stopped else None,
        )


watch = ScheduledJobsWatch()
