"""`tienda_nube.orders_shadow` (tn-pedidos-sombra S5): every 10 minutes, build the GBP order Pricing would send for each TN
order new or changed since its row was built, and compare the rows not yet `match` with GBP's own order
(`app.services.tn_pedidos_sombra.runner`).

Schedule-only, shadow only: it reads the TN mirror, the links, the customers and Pricing's mirror of GBP's order tables,
and writes only `tn_order_gbp`. Nothing is sent to GBP or Tienda Nube. A batch is bounded (100 orders); the next run
takes the rest. A failure reports only the exception class: its text can carry an order's data.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta

from app.core.database import get_background_db
from app.services.tn_pedidos_sombra.runner import run_shadow
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

# Under this much time left before `ctx.deadline`, no run is started.
MIN_SEGUNDOS = 10


def _left(ctx: WorkerContext) -> float:
    return (ctx.deadline - datetime.now(UTC)).total_seconds()


class TnPedidosSombraHandler:
    """`JobHandler` for `tienda_nube.orders_shadow`."""

    name = "tienda_nube.orders_shadow"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=10)
    run_at_local: time | None = None
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})
        if _left(ctx) < MIN_SEGUNDOS:
            return JobResult(success=True, detail={"skipped": "deadline"})

        def keep_going() -> bool:
            return not ctx.stop_requested() and _left(ctx) >= MIN_SEGUNDOS

        try:
            with get_background_db() as db:
                summary = run_shadow(db, now=datetime.now(UTC), keep_going=keep_going)
        except Exception as error:  # noqa: BLE001 - reported by class; the text may carry order data
            logger.warning("tienda_nube.orders_shadow: run failed: %s", type(error).__name__)
            return JobResult(success=False, error=type(error).__name__)
        detail = summary.detail()
        if summary.built or summary.errors:
            logger.info("tienda_nube.orders_shadow: %s", detail)
        return JobResult(success=True, detail=detail)


handler = TnPedidosSombraHandler()
