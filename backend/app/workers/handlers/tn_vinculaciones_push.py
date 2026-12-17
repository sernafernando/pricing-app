"""`tienda_nube.vinculaciones_push` (tn-vinculaciones S6, S7 and the TN push outbox): every minute, the DUE rows of
`tn_push_pendiente` (`app.services.tn_vinculaciones.empuje.drenar`).

Schedule-only. Only the items enqueued by a change of theirs (`encolar.encolar_tn`: the card percentage, the Web
Transferencia switch or price, the stock sync) or by the nightly review (`tienda_nube.vinculaciones_revision`) are
evaluated, 50 items per batch; nothing that was not enqueued is read or pushed. Our values come from Pricing's tables
only (GBP's report 78 is never read, L11). For the pilot rows of those items, each run reads TN's live stock (paced by
this process's `tn_api_pacer`; a 429 stops the reads and the batch pushes nothing) and logs TN changes made without
us as 'externo', following them instead of fighting them. Shadow rows ("would push") are written whether
`TN_PUSH_PILOTO_HABILITADO` is on or off; real pushes only with the flag on, paced, with 429 backoff. A done row is
deleted unless re-enqueued meanwhile; a failed one is retried after 1, 2, 4, 8 ... 60 minutes. Between reads and
batches the run stops when the worker is stopping or `ctx.deadline` is near.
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
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None
    # Like `tienda_nube.sync`: the nightly review's ~92 paced live stock reads (0.5 s apart, ~46 s) plus the pushes
    # fit with room; an ordinary minute evaluates a handful of items.
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})
        if _quedan(ctx) < MIN_SEGUNDOS:
            return JobResult(success=True, detail={"skipped": "deadline"})

        def seguir() -> bool:
            return not ctx.stop_requested() and _quedan(ctx) >= MIN_SEGUNDOS

        with get_background_db() as db:
            drenaje = empuje.drenar(
                db,
                habilitado=settings.TN_PUSH_PILOTO_HABILITADO,
                nuevo_cliente=TiendaNubeProductClient,
                pacer=pacer,
                seguir=seguir,
            )
        detalle = drenaje.detalle()
        if drenaje.items:
            logger.info("tienda_nube.vinculaciones_push: %s", detalle)
        return JobResult(success=True, detail=detalle)


handler = TnVinculacionesPushHandler()
