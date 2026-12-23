"""`whatsapp.reconcile`: every 5 min, GET each active phone's new WhatsApp messages from WAHA and store them. A phone
WAHA's webhook feeds (`routers/whatsapp_webhook.py`) is polled every 30 min instead, as its fallback.

No cron: a schedule-only handler on the main worker (`pricing-worker.service` / `REGISTRY`), in its own thread so a
slow WAHA never delays `order_metrics.drain`. The first run is the backfill of the session's whole history. Read-only
toward WhatsApp. Unset `WAHA_URL`/`WAHA_API_KEY` = nothing runs. Errors are reported by status code or exception type
only: never a message text, phone or the key.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Any, Callable, Optional

from sqlalchemy import func, select

from app.core import database
from app.core.config import settings
from app.models.whatsapp import WhatsappPhone
from app.services.whatsapp.reconcile import SessionFactory, reconcile_phone
from app.services.whatsapp.waha_client import WahaClient, WahaError
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "whatsapp.reconcile"


# A line WAHA's webhook fed in this window is polled only once per window (the fallback for a lost event); a line with
# no webhook event in it (not configured yet, or down) keeps the 5-minute poll.
WEBHOOK_FALLBACK = timedelta(minutes=30)


def _active_phones(session_factory: SessionFactory, now: datetime) -> list[tuple[int, str]]:
    """The active phones this run polls (owner L5, whatsapp-vendedores-tarea.md)."""
    desde = now - WEBHOOK_FALLBACK
    p = WhatsappPhone
    al_dia = (p.webhook_last_at >= desde) & (p.last_reconciled_at >= desde)
    with session_factory() as db:
        q = select(p.id, p.session).where(p.active.is_(True), ~func.coalesce(al_dia, False))
        return [tuple(r) for r in db.execute(q.order_by(p.id)).all()]


class WhatsappReconcileHandler:
    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=5)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 240

    def __init__(
        self,
        *,
        client_factory: Optional[Callable[[], Any]] = None,
        session_factory: Optional[SessionFactory] = None,
        now: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._client_factory = client_factory or (lambda: WahaClient(settings.WAHA_URL, settings.WAHA_API_KEY))
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._now = now or (lambda: datetime.now(UTC))

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.WAHA_URL or not settings.WAHA_API_KEY:
            return JobResult(success=True, detail={"skipped": "waha_not_configured"})
        client = self._client_factory()
        try:
            return self._run(ctx, client)
        finally:
            close = getattr(client, "close", None)
            if close:
                close()

    def _run(self, ctx: WorkerContext, client: Any) -> JobResult:
        def should_stop() -> bool:
            return ctx.stop_requested() or self._now() >= ctx.deadline

        detail: dict[str, Any] = {}
        errors: list[str] = []
        for phone_id, session in _active_phones(self._session_factory, self._now()):
            try:
                detail[session] = reconcile_phone(
                    self._session_factory, client, phone_id, now=self._now(), should_stop=should_stop
                )
            except WahaError as exc:
                detail[session] = {"error": str(exc)}
            except Exception as exc:  # noqa: BLE001 -- one phone never stops the others; the type only, never the text
                detail[session] = {"error": type(exc).__name__}
            if "error" in detail[session]:
                errors.append(f"{session}: {detail[session]['error']}")
                logger.warning("%s: %s", HANDLER_NAME, errors[-1])
        return JobResult(success=not errors, detail=detail, error="; ".join(errors) or None)


reconcile = WhatsappReconcileHandler()
