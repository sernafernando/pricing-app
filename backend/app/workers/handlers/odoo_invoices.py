"""`odoo.invoices` (odoo-roadmap track C, P6): sends the invoices and credit notes asked for in Venta por fuera to Odoo
and ARCA (`services/ventas_documentos_envio`), and brings their PDFs.

In its own thread, every few seconds: the operator is waiting for the CAE, and ARCA may take a minute and a half, which
must not delay `order_metrics.drain`. With nothing due a run is one indexed read. No cron.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Optional

from app.core import database
from app.services import ventas_documentos_envio as envio
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "odoo.invoices"


class OdooInvoicesHandler:
    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(seconds=5)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 240

    def __init__(self, *, sesion: Optional[envio.Sesion] = None) -> None:
        self._sesion = sesion or (lambda: database.get_background_db())
        self._retenidos = 0

    def run(self, ctx: WorkerContext) -> JobResult:
        cuenta = envio.enviar_pendientes(
            self._sesion, lambda: not ctx.stop_requested() and datetime.now(UTC) < ctx.deadline
        )
        retenidos = cuenta.get("held", 0)
        if retenidos and retenidos != self._retenidos:  # not every 5 seconds
            logger.warning("%s: %s documents wait: Odoo is not set up, or not in homologation", HANDLER_NAME, retenidos)
        elif cuenta and not retenidos:
            logger.info("%s: %s", HANDLER_NAME, cuenta)
        self._retenidos = retenidos
        return JobResult(success="error" not in cuenta, detail=cuenta)


handler = OdooInvoicesHandler()
