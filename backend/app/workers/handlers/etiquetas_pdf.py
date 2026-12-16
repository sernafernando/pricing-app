"""`etiquetas.pdf_comerciales`: fetch and store the ML PDF of the Flex comercial labels of each print batch.

Schedule-only (`channels=()`), every minute on the main worker. The print only queues a row
(`preparacion_etiquetas/pdf_comerciales.encolar`); this pass fetches it from ML 50 labels per call, merges and stores
one file, retrying with backoff (`pdf_comerciales.procesar`). Holds no session while ML answers.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta

from app.core.database import get_background_db
from app.services import ml_webhook_service
from app.services.preparacion_etiquetas import pdf_comerciales
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "etiquetas.pdf_comerciales"


class EtiquetasPdfComercialesHandler:
    """`JobHandler` that drains the due `etiquetas_pdf` rows."""

    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None

    def run(self, ctx: WorkerContext) -> JobResult:
        try:
            hechos = pdf_comerciales.procesar(
                get_background_db,
                ml_webhook_service.fetch_shipment_labels_pdf,
                datetime.now(UTC),
                deadline=ctx.deadline,
            )
        except Exception as exc:
            logger.warning("%s: pass failed: %s", HANDLER_NAME, exc)
            return JobResult(success=False, error=f"{type(exc).__name__}: {exc}")
        if hechos:
            logger.info("%s: handled=%s", HANDLER_NAME, hechos)
        return JobResult(success=True, detail={"handled": hechos})


etiquetas_pdf_comerciales = EtiquetasPdfComercialesHandler()
