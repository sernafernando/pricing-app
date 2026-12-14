"""`mail.sync`: every 2 minutes, read the new mail of every active mailbox into Pricing (handoffs/mail-imap-plan.md E2).

No cron: a schedule-only handler on the main worker (`REGISTRY`), in its own thread so a slow mail server never delays
`order_metrics.drain`. Polling instead of IMAP IDLE: one short login per mailbox per run, so the worker never holds
one open connection per mailbox (Ferozo limits them). Read-only toward the server. Between 01:00 and 06:00 each run also reads one batch of each folder's history,
newest first, until it is all in (`servicio.LOTE_BACKFILL`). Without `MAIL_CREDENTIALS_KEYS`
nothing runs. Errors are reported by type only, never their text (it may hold an address or a server answer).
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Callable, Optional

from app.core import database
from app.core.config import settings
from app.services.mail import sync as servicio
from app.workers.scheduling import ARGENTINA_TZ
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "mail.sync"
# The night window for the one-time history backfill (Argentina time): low load on the database and the mail server.
NOCHE_DESDE, NOCHE_HASTA = time(1, 0), time(6, 0)


class MailSyncHandler:
    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=2)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 100

    def __init__(
        self,
        *,
        session_factory: Optional[servicio.SessionFactory] = None,
        conectar: Optional[Callable[..., servicio.ConexionImap]] = None,
        now: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._conectar = conectar or servicio.conectar_imap
        self._now = now or (lambda: datetime.now(UTC))
        self._ultimo_barrido: Optional[date] = None  # the night of the last full link sweep

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.MAIL_CREDENTIALS_KEYS:
            return JobResult(success=True, detail={"skipped": "mail_not_configured"})
        local = self._now().astimezone(ARGENTINA_TZ)
        noche = NOCHE_DESDE <= local.time() < NOCHE_HASTA
        barrido = noche and self._ultimo_barrido != local.date()
        try:
            detalle = servicio.sincronizar(
                self._session_factory,
                conectar=self._conectar,
                should_stop=lambda: ctx.stop_requested() or self._now() >= ctx.deadline,
                backfill=noche,
                barrido_completo=barrido,
            )
            if barrido:
                self._ultimo_barrido = local.date()
        except Exception as exc:  # noqa: BLE001 -- the type only, never the text
            logger.warning("%s: %s", HANDLER_NAME, type(exc).__name__)
            return JobResult(success=False, detail={"error": type(exc).__name__}, error=type(exc).__name__)
        return JobResult(success=detalle["errores"] == 0, detail=detalle)


sync = MailSyncHandler()
