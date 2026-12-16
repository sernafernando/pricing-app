"""`tienda_nube.vinculaciones_push` (tn-vinculaciones S6, S7): every 15 minutes, the "Fallan en GBP" pilot rows whose
price or stock changed on our side since their baseline (`app.services.tn_vinculaciones.empuje`).

Schedule-only. Our values come from Pricing's tables only (GBP's report 78 is never read, L11). Each run reads TN's
live stock of the pilot rows (paced by this process's `tn_api_pacer`; a 429 stops the reads and the run pushes
nothing) and logs TN changes made without us as 'externo', following them instead of fighting them. Shadow rows
("would push") are written whether `TN_PUSH_PILOTO_HABILITADO` is on or off; real pushes only with the flag on, paced,
with 429 backoff. Between reads and batches the run stops when the worker is stopping or `ctx.deadline` is near.
Nothing is read when the pilot has no rows.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta

from app.core.config import settings
from app.core.database import get_background_db
from app.services.tienda_nube_product_client import TiendaNubeProductClient
from app.services.tn_api_pacer import pacer
from app.services.tn_vinculaciones import empuje
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

# Under this much time left before `ctx.deadline`, no run or batch is started.
MIN_SEGUNDOS = 10


def _quedan(ctx: WorkerContext) -> float:
    return (ctx.deadline - datetime.now(UTC)).total_seconds()


class TnVinculacionesPushHandler:
    """`JobHandler` for `tienda_nube.vinculaciones_push`."""

    name = "tienda_nube.vinculaciones_push"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=15)
    run_at_local: time | None = None
    # Like `tienda_nube.sync`: ~92 paced live stock reads (0.5 s apart, ~46 s) plus two batches of 50 fit with room.
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})
        if _quedan(ctx) < MIN_SEGUNDOS:
            return JobResult(success=True, detail={"skipped": "deadline"})

        def seguir() -> bool:
            return not ctx.stop_requested() and _quedan(ctx) >= MIN_SEGUNDOS

        with get_background_db() as db:
            ronda = empuje.ronda(
                db,
                habilitado=settings.TN_PUSH_PILOTO_HABILITADO,
                nuevo_cliente=TiendaNubeProductClient,
                pacer=pacer,
                seguir=seguir,
            )
        detalle = ronda.detalle()
        logger.info("tienda_nube.vinculaciones_push: %s", detalle)
        return JobResult(success=True, detail=detalle)


handler = TnVinculacionesPushHandler()
