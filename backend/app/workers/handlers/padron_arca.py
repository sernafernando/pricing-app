"""`padron.arca` (padron-propio-arca): the nightly refresh of the own tax registry from ARCA. No cron.

Every 2 minutes, but only between 01:00 and 06:00 Argentina time and with the switch ON (it ships OFF): one bounded run
of `partner_tax.refresh.run_night`. Many short runs instead of a long one because the job shares the drain pass with
the sales drain, and because the shared AFIP HTTP client allows one AFIP job at a time in the process. When ARCA is down
the job pauses for `PAUSE`. It always reports success: a failed job would be run again on every pass.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_background_db
from app.services import afip_service
from app.services.clientes_condicion_iva import CONSULTA_TIMEOUT_SECONDS
from app.services.partner_tax import refresh
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

NIGHT_START = time(1, 0)
NIGHT_END = time(6, 0)
PAUSE = timedelta(minutes=30)


class PadronArcaHandler:
    """`JobHandler` for `padron.arca`."""

    name = "padron.arca"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=2)
    run_at_local: time | None = None
    # No call starts with less than one ARCA timeout left, so about 30 s of work.
    deadline_seconds = 45

    def __init__(self) -> None:
        # In memory on purpose: a restarted worker may simply try ARCA again.
        self._paused_until: datetime | None = None

    def run(self, ctx: WorkerContext) -> JobResult:
        now = datetime.now(UTC)
        local = now.astimezone(ARGENTINA_TZ)
        if not NIGHT_START <= local.time() < NIGHT_END:
            return JobResult(success=True, detail={"skipped": "daytime"})
        if self._paused_until and now < self._paused_until:
            return JobResult(success=True, detail={"skipped": "arca_down"})

        def keep_going() -> bool:
            left = (ctx.deadline - datetime.now(UTC)).total_seconds()
            return not ctx.stop_requested() and left >= CONSULTA_TIMEOUT_SECONDS

        try:
            summary = asyncio.run(_run(keep_going, local))
        except (SQLAlchemyError, RuntimeError, TypeError, ValueError, KeyError, AttributeError) as error:
            # Only the class: a database error's text can carry a CUIT.
            logger.warning("padron.arca: run failed: %s", type(error).__name__)
            self._paused_until = now + PAUSE
            return JobResult(success=True, detail={"error": type(error).__name__})
        if summary is None:
            return JobResult(success=True, detail={"skipped": "disabled"})
        self._paused_until = now + PAUSE if summary.arca_down else None
        detail: dict[str, Any] = {
            "marked": summary.marked,
            "asked": summary.asked,
            "failed": summary.failed,
            "pending": summary.pending,
            "arca_down": summary.arca_down,
        }
        if summary.asked or summary.marked is not None:
            logger.info("padron.arca: %s", detail)
        return JobResult(success=True, detail=detail)


async def _run(keep_going: Callable[[], bool], local: datetime) -> refresh.NightSummary | None:
    """The run under its own event loop; the shared AFIP HTTP client is closed before the loop ends."""
    try:
        return await refresh.run_night(get_background_db, today=local.date(), keep_going=keep_going)
    finally:
        await afip_service.cerrar_http_client()


handler = PadronArcaHandler()
