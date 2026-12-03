"""`anura.llamadas` (anura-etapa1 S1, S5): every 5 min on the main worker, no cron.

A refused refresh token is logged and alerted ONCE and stops the polling; the app never asks for a new offline token.
A network error or a failed call is retried on the next run. Nothing it reports carries a token."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.services.anura.client import AnuraError, AnuraTokenError
from app.workers.context import WorkerContext
from app.workers.handlers import anura_llamadas as module
from app.workers.handlers.anura_llamadas import HANDLER_NAME, AnuraLlamadasHandler, sync
from app.workers.registry import REGISTRY

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
CONFIGURED = SimpleNamespace(
    ANURA_CLIENT_ID="pricing",
    ANURA_CLIENT_PASSWORD="client-password-secret",
    ANURA_REFRESH_TOKEN="offline-refresh-secret",
    ANURA_API_URL="https://api.test/GCAPI/rest",
    ANURA_TOKEN_URL="https://sso.test/token",
)


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=NOW + timedelta(seconds=240))


def _handler(monkeypatch, outcomes: list, alerts: list[str]) -> AnuraLlamadasHandler:
    monkeypatch.setattr(module, "settings", CONFIGURED)
    monkeypatch.setattr(module, "send_to_owner", lambda message: alerts.append(message) or "sent")

    def fake_sync(session_factory, client, *, now, should_stop, tiempo_restante):
        assert tiempo_restante() == 240.0  # the handler budget left, from its deadline
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(module, "sincronizar", fake_sync)
    client = SimpleNamespace(close=lambda: None)
    return AnuraLlamadasHandler(client_factory=lambda tokens: client, session_factory=_SinFila, now=lambda: NOW)


class _SinFila:
    """A session with no stored rotated token (the .env one is used)."""

    def __enter__(self) -> "_SinFila":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def get(self, *args, **kwargs) -> None:
        return None


def test_registered_on_the_main_worker_every_five_minutes_in_its_own_thread() -> None:
    assert sync in REGISTRY
    assert sync.name == HANDLER_NAME == "anura.llamadas"
    assert sync.interval == timedelta(minutes=5)
    assert sync.channels == ()
    assert sync.run_at_local is None
    assert sync.own_thread is True


def test_without_anura_settings_it_does_nothing(monkeypatch) -> None:
    monkeypatch.setattr(module, "settings", SimpleNamespace(**{**vars(CONFIGURED), "ANURA_REFRESH_TOKEN": None}))
    handler = AnuraLlamadasHandler(client_factory=lambda tokens: (_ for _ in ()).throw(AssertionError("no client")))
    result = handler.run(_ctx())
    assert (result.success, result.detail) == (True, {"skipped": "anura_not_configured"})


def test_a_run_reports_what_the_sync_stored(monkeypatch) -> None:
    detail = {"nuevas": 3, "backfill_hasta": "2026-11-30", "backfill_completo": False}
    result = _handler(monkeypatch, [detail], []).run(_ctx())
    assert (result.success, result.detail) == (True, detail)


def test_a_refused_token_alerts_once_and_stops_polling(monkeypatch) -> None:
    alerts: list[str] = []
    outcomes: list = [AnuraTokenError("token", status=400)]
    handler = _handler(monkeypatch, outcomes, alerts)

    first = handler.run(_ctx())
    second = handler.run(_ctx())

    assert first.success is False
    assert first.error == "Anura token: HTTP 400"
    assert second.detail == {"skipped": "anura_token_refused"}
    assert outcomes == []  # the second run never reached Anura
    assert len(alerts) == 1
    assert "ANURA_REFRESH_TOKEN" in alerts[0]
    for text in (*alerts, first.error, str(first.detail)):
        assert "offline-refresh-secret" not in text and "client-password-secret" not in text


def test_a_transient_error_is_retried_on_the_next_run_without_an_alert(monkeypatch) -> None:
    alerts: list[str] = []
    outcomes: list = [AnuraError("cdrs", status=502), {"nuevas": 0, "backfill_hasta": None, "backfill_completo": True}]
    handler = _handler(monkeypatch, outcomes, alerts)

    first = handler.run(_ctx())
    second = handler.run(_ctx())

    assert (first.success, first.error) == (False, "Anura cdrs: HTTP 502")
    assert second.success is True
    assert alerts == []


def test_an_unexpected_error_reports_its_type_only(monkeypatch) -> None:
    outcomes: list = [ValueError("1123456789 Cliente Uno")]
    result = _handler(monkeypatch, outcomes, []).run(_ctx())
    assert (result.success, result.error) == (False, "ValueError")
