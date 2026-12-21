"""`clasica.auto_delete`: the daily automatic Clásica price deletion (odd/tasks/clasica-auto-delete.md). No cron.

Daily at 06:30 Argentina time in the drain pass of the ML worker (`pricing-worker-ml`), after `stock.snapshot` (06:00)
took the day's stock photo the "without stock for N days" condition reads; it reads the ML store's publications for
the "every publication paused for N1 days" one. It calls no Mercado Libre endpoint. Commits per chunk
(`services.clasica_auto_delete.run_auto_delete`); a failure keeps what committed and the job stays due.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta

from app.core.database import get_background_db
from app.services import clasica_auto_delete
from app.services.ml_daily_metrics import board
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)


class ClasicaAutoDeleteHandler:
    """`JobHandler` for `clasica.auto_delete`."""

    name = "clasica.auto_delete"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = None
    run_at_local: time | None = time(6, 30)
    # A few grouped reads over the priced products and one short write per deleted price: seconds to a minute.
    deadline_seconds = 600

    def run(self, ctx: WorkerContext) -> JobResult:
        day = board.today_business()
        try:
            with get_background_db() as db:
                # Stops between chunks 30 s before the deadline; the rest is deleted on the next run.
                detail = clasica_auto_delete.run_auto_delete(
                    db, day, datetime.now(UTC), deadline=ctx.deadline - timedelta(seconds=30)
                )
        except Exception as exc:  # logged and retried on the next pass; finished chunks stay committed
            logger.exception("clasica.auto_delete failed")
            return JobResult(success=False, detail={"fecha": day.isoformat()}, error=f"{type(exc).__name__}: {exc}")
        detail = {"fecha": day.isoformat(), **detail}
        logger.info("clasica.auto_delete: %s", detail)
        return JobResult(success=True, detail=detail)


auto_delete = ClasicaAutoDeleteHandler()
