"""`tienda_nube.vinculaciones_revision` (tn-vinculaciones, the TN push outbox): every night at 03:00 (Argentina, the
`run_at_local` convention of the other nightly jobs), every item with a TN link is enqueued (`encolar.encolar_tn`,
motivo `revision_nocturna`) and nothing else: the minute drain (`tienda_nube.vinculaciones_push`) evaluates them,
50 at a time. It catches what no hook enqueued (writers of the Web Transferencia price that are not wired, a link
changed by hand, TN changed without us) and resets the backoff of rows that kept failing.
"""

from __future__ import annotations

import logging
from datetime import time, timedelta

from app.core.database import get_background_db
from app.services.tn_vinculaciones.encolar import MOTIVO_REVISION, encolar_tn
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)


class TnVinculacionesRevisionHandler:
    """`JobHandler` for `tienda_nube.vinculaciones_revision`."""

    name = "tienda_nube.vinculaciones_revision"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = None
    run_at_local: time | None = time(3, 0)

    def run(self, ctx: WorkerContext) -> JobResult:
        if ctx.stop_requested():
            return JobResult(success=True, detail={"skipped": "stopping"})
        with get_background_db() as db:
            encolados = encolar_tn(db, None, MOTIVO_REVISION)
        logger.info("tienda_nube.vinculaciones_revision: %d items enqueued", encolados)
        return JobResult(success=True, detail={"encolados": encolados})


handler = TnVinculacionesRevisionHandler()
