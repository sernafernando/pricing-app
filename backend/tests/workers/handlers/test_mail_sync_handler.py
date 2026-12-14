"""`mail.sync` worker job: skipped without encryption keys, reports the pass and stops at the deadline."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from app.core.config import settings
from app.services.mail import sync as servicio
from app.workers.context import WorkerContext
from app.workers.handlers.mail_sync import HANDLER_NAME, MailSyncHandler, sync

AHORA = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _ctx(deadline: datetime) -> WorkerContext:
    return WorkerContext(deadline=deadline, stop_requested=lambda: False)


def test_it_is_registered_every_two_minutes_in_its_own_thread():
    assert (sync.name, HANDLER_NAME) == ("mail.sync", "mail.sync")
    assert (sync.interval, sync.own_thread, sync.channels) == (timedelta(minutes=2), True, ())


def test_without_keys_nothing_runs(monkeypatch):
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", None)
    llamado = []
    monkeypatch.setattr(servicio, "sincronizar", lambda *a, **k: llamado.append(1))
    resultado = MailSyncHandler(now=lambda: AHORA).run(_ctx(AHORA + timedelta(seconds=90)))
    assert (resultado.success, resultado.detail, llamado) == (True, {"skipped": "mail_not_configured"}, [])


def test_reports_the_pass_and_passes_the_deadline(monkeypatch, db):
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", "x")
    vistos = {}

    def sincronizar(session_factory, *, conectar, should_stop, backfill, barrido_completo):
        vistos["stop"], vistos["backfill"] = should_stop(), backfill
        vistos.setdefault("barridos", []).append(barrido_completo)
        return {"buzones": 1, "nuevos": 3, "errores": 0}

    monkeypatch.setattr(servicio, "sincronizar", sincronizar)
    handler = MailSyncHandler(session_factory=lambda: nullcontext(db), now=lambda: AHORA)
    resultado = handler.run(_ctx(AHORA - timedelta(seconds=1)))
    assert (resultado.success, resultado.detail, vistos["stop"]) == (
        True,
        {"buzones": 1, "nuevos": 3, "errores": 0},
        True,
    )
