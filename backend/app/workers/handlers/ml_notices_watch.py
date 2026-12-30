"""`ml_notices.watch`: tells the owner when Mercado Libre's notices are late, and when they are up to date again.

ml-webhook stores each notice at once, and its second program finishes it. If that program stops, or ml-webhook does not
answer, sales and shipments stop moving here without an error anywhere. An ml-webhook that does not have the status yet
(404) has no second program either: nothing to tell.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any

import httpx

from app.core.config import settings
from app.core.database import get_background_db
from app.models.worker_job_state import WorkerJobState
from app.services import wabot_client
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

NAME = "ml_notices.watch"
LATE = timedelta(minutes=5)
UP_TO_DATE = timedelta(minutes=1)  # well under LATE: around the limit it would tell and take back all the time


class NotInstalled(Exception):
    """This ml-webhook does not have the status route."""


def _fetch() -> dict[str, Any]:
    """How many notices wait and for how long the oldest one has."""
    response = httpx.get(f"{settings.ML_WEBHOOK_BASE_URL}/api/ml/queue-status", timeout=10)
    if response.status_code == 404:
        raise NotInstalled
    response.raise_for_status()
    notices = response.json()["notices"]
    return {"pending": int(notices["pending"]), "oldest_seconds": float(notices["oldest_seconds"])}


def _previous() -> dict[str, Any]:
    with get_background_db() as db:
        own = db.query(WorkerJobState.detail).filter(WorkerJobState.name == NAME).scalar() or {}
    return (own.get("last_result") or {}).get("detail") or {}


def _alert_owner(message: str) -> bool:
    outcome = wabot_client.send_to_owner(message)
    if outcome != "sent":
        logger.error("ml_notices.watch: the owner could not be told (%s): %s", outcome, message)
    return outcome == "sent"


class MlNoticesWatch:
    """`JobHandler` for `ml_notices.watch`."""

    name = NAME
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None
    own_thread = True  # a hung ml-webhook takes 10 s to give up: the sales pass must not wait for it

    def __init__(
        self,
        *,
        fetch: Callable[[], dict[str, Any]] = _fetch,
        previous: Callable[[], dict[str, Any]] = _previous,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        alert: Callable[[str], bool] = _alert_owner,
    ) -> None:
        self._fetch, self._previous, self._clock, self._alert = fetch, previous, clock, alert

    def run(self, ctx: WorkerContext) -> JobResult:
        previous, now = self._previous(), self._clock()
        told, silent_since = bool(previous.get("told")), None
        try:
            status = self._fetch()
        except NotInstalled:
            return JobResult(success=True, detail={"installed": False})
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            # A restart of ml-webhook takes seconds: silence counts as late only when it lasts.
            silent_since = previous.get("silent_since") or now.isoformat()
            since = datetime.fromisoformat(silent_since)
            status, late, up_to_date = {}, now - since > LATE, False
            why = f"ml-webhook does not answer: {type(error).__name__}"
            message = (
                f"⚠️ Pricing: ml-webhook no contesta desde las {since.astimezone(ARGENTINA_TZ):%H:%M}. "
                "No están entrando los avisos de Mercado Libre."
            )
        else:
            waiting = timedelta(seconds=status["oldest_seconds"])
            late, up_to_date = waiting > LATE, waiting <= UP_TO_DATE
            minutes, pending = int(waiting.total_seconds() // 60), status["pending"]
            why = f"{pending} notices waiting, the oldest for {minutes} min"
            message = (
                f"⚠️ Pricing: los avisos de Mercado Libre vienen atrasados {minutes} minutos "
                f"({pending} sin procesar). No se pierden: quedan guardados en ml-webhook (servicio worker_notices)."
            )
        if late and not told:
            told = self._alert(message)
        elif told and up_to_date:
            told = not self._alert("✅ Pricing: los avisos de Mercado Libre están al día otra vez.")
        return JobResult(
            success=not late,
            detail={**status, "told": told, "silent_since": silent_since},
            error=why if late else None,
        )


watch = MlNoticesWatch()
