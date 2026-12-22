"""`tienda_nube.orders_gbp` (tn-pedidos-gbp): every 5 minutes, one bounded run of "Pricing creates each TN order in GBP"
(`app.services.tn_pedidos_gbp.envio.run_envio`).

With the switch of the "Pedidos" tab OFF (the default) a run reads the switch and stops: no GBP call. One run at a time
across processes (session advisory lock `RUN_LOCK_KEY`, `advisory_lock.single_flight`), on top of the per-order claim
that already keeps an order from being sent twice. A failure reports only the exception class: its text can carry an
order's data.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.core import advisory_lock
from app.core.database import get_background_db
from app.services import afip_service
from app.services.tn_pedidos_gbp import envio
from app.services.tn_pedidos_gbp.envio import EnvioSummary, run_envio
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "tienda_nube.orders_gbp"
# 84_217_xxx family of single-flight keys.
RUN_LOCK_KEY = 84_217_041
# Under this much time left before `ctx.deadline`, no order is started (a send takes a few GBP calls).
MIN_SEGUNDOS = 30


def _left(ctx: WorkerContext) -> float:
    return (ctx.deadline - datetime.now(UTC)).total_seconds()


async def _enviar(db: Session, keep_going: Callable[[], bool]) -> EnvioSummary:
    """The run under its own event loop; the shared AFIP HTTP client (CUIT buyers) is closed before the loop ends."""
    try:
        return await run_envio(db, now=datetime.now(UTC), keep_going=keep_going)
    finally:
        await afip_service.cerrar_http_client()


class TnPedidosGbpHandler:
    """`JobHandler` for `tienda_nube.orders_gbp`."""

    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=5)
    run_at_local: time | None = None
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})

        def keep_going() -> bool:
            return not ctx.stop_requested() and _left(ctx) >= MIN_SEGUNDOS

        try:
            with get_background_db() as db:
                postgres = db.get_bind().dialect.name == "postgresql"
                with advisory_lock.single_flight(RUN_LOCK_KEY, postgres=postgres) as blocked:
                    if blocked == advisory_lock.LOCKED:
                        return JobResult(success=True, detail={"skipped": "locked"})
                    if blocked is not None:
                        return JobResult(success=False, detail={"skipped": blocked}, error=blocked)
                    resumen = asyncio.run(_enviar(db, keep_going))
        except Exception as error:  # noqa: BLE001 - reported by class; the text may carry order data
            logger.warning("%s: run failed: %s", HANDLER_NAME, type(error).__name__)
            return JobResult(success=False, error=type(error).__name__)
        detail = resumen.detail()
        if resumen.created or resumen.uncertain or resumen.failed or resumen.customers:
            logger.info("%s: %s", HANDLER_NAME, detail)
        return JobResult(success=True, detail=detail)


handler = TnPedidosGbpHandler()

__all__ = ["handler", "envio", "run_envio", "get_background_db"]
