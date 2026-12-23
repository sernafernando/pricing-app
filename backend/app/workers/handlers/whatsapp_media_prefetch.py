"""`whatsapp.media_prefetch`: every 2 min, bring the media of the last day's messages into the disk cache (B3c).

WhatsApp drops old media, so the inbox's photos, documents and audio are fetched from WAHA while they still exist
(`whatsapp_media.prefetch`: GET only, never the test session, bounded cache with LRU, size limit). No cron: a
schedule-only handler on the main worker, in its own thread so a slow WAHA never delays `order_metrics.drain`.
Rate-limited: at most LIMITE requests per run, PAUSA seconds apart. Unset `WAHA_URL`/`WAHA_API_KEY`, or
`WHATSAPP_MEDIA_PREFETCH=false`, = nothing runs. Reports counts only: never a message text, phone or the key.
"""

from __future__ import annotations

import time as _time
from datetime import UTC, datetime, time, timedelta
from typing import Callable, Optional

from app.core import database
from app.core.config import settings
from app.services import whatsapp_media
from app.workers.context import JobResult, WorkerContext

HANDLER_NAME = "whatsapp.media_prefetch"
VENTANA = timedelta(hours=24)  # older messages were already tried by earlier runs (or the backfill)
LIMITE = 30  # WAHA requests per run (~15 new media files a day today)
PAUSA = 1.0  # seconds between WAHA requests


class WhatsappMediaPrefetchHandler:
    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=2)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 100

    def __init__(
        self,
        *,
        session_factory: Optional[Callable] = None,
        now: Optional[Callable[[], datetime]] = None,
        dormir: Callable[[float], None] = _time.sleep,
    ) -> None:
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._now = now or (lambda: datetime.now(UTC))
        self._dormir = dormir

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.WAHA_URL or not settings.WAHA_API_KEY:
            return JobResult(success=True, detail={"skipped": "waha_not_configured"})
        if not settings.WHATSAPP_MEDIA_PREFETCH:
            return JobResult(success=True, detail={"skipped": "prefetch_off"})
        r = whatsapp_media.prefetch(
            self._session_factory,
            self._now() - VENTANA,
            limite=LIMITE,
            pausa=PAUSA,
            dormir=self._dormir,
            should_stop=lambda: ctx.stop_requested() or self._now() >= ctx.deadline,
        )
        # A WAHA outage is reported, not raised: the next run tries again.
        return JobResult(success=r["errores"] == 0, detail=r, error=f"{r['errores']} errores" if r["errores"] else None)


prefetch = WhatsappMediaPrefetchHandler()
