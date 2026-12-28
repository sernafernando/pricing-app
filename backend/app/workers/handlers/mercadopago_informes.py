"""`mercadopago.informes`: makes the reports of transfers that users ask for (`app.services.mercadopago.informes`).

Every minute, no cron, in its own thread: downloading a report must not delay the sales. With nothing asked it is one
query and Mercado Pago is not called."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

from app.core import database
from app.services.mercadopago.informes import procesar
from app.workers.context import JobResult, WorkerContext


class MercadoPagoInformesHandler:
    name = "mercadopago.informes"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None
    own_thread = True
    deadline_seconds = 600

    def run(self, ctx: WorkerContext) -> JobResult:
        detail = procesar(
            lambda: database.get_background_db(),
            parar=lambda: ctx.stop_requested() or datetime.now(UTC) >= ctx.deadline,
        )
        return JobResult(success=detail["fallos"] == 0, detail=detail)


informes = MercadoPagoInformesHandler()
