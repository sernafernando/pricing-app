"""`mercadopago.releases`: keeps the copy of what Mercado Pago will release (`services.mercadopago.pending_releases`).

Every 5 minutes, no cron, in its own thread: today is read again every 15 minutes and the other days every 2 hours."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

from app.core import database
from app.core.config import settings
from app.services.mercadopago.pending_releases import refresh
from app.workers.context import JobResult, WorkerContext


class MercadoPagoReleasesHandler:
    name = "mercadopago.releases"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=5)
    run_at_local: time | None = None
    own_thread = True
    deadline_seconds = 600

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.ML_USER_ID:
            return JobResult(success=True, detail={"skipped": "no Mercado Pago account configured"})
        detail = refresh(
            lambda: database.get_background_db(),
            stop=lambda: ctx.stop_requested() or datetime.now(UTC) >= ctx.deadline,
        )
        return JobResult(success=detail["failed"] == 0, detail=detail)


releases = MercadoPagoReleasesHandler()
