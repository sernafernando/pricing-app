"""`anura.llamadas` (anura-etapa1 S1, S5): every 5 min on the main worker, no cron.

A refused refresh token is handed to `renovacion.renovar` (its rules: tests/services/anura/test_anura_renovacion_postgres).
A network error or a failed call is retried on the next run. Nothing it reports carries a token."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.services.anura import renovacion
from app.services.anura.client import AnuraError, AnuraRateLimitError, AnuraTokenError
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
    ANURA_RENOVAR_DIAS=18,
    is_dev_or_test=False,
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
    monkeypatch.setattr(module, "settings", SimpleNamespace(**{**vars(CONFIGURED), "ANURA_CLIENT_PASSWORD": None}))
    handler = AnuraLlamadasHandler(client_factory=lambda tokens: (_ for _ in ()).throw(AssertionError("no client")))
    result = handler.run(_ctx())
    assert (result.success, result.detail) == (True, {"skipped": "anura_not_configured"})


def test_a_run_reports_what_the_sync_stored(monkeypatch) -> None:
    detail = {"nuevas": 3, "backfill_hasta": "2026-11-30", "backfill_completo": False}
    result = _handler(monkeypatch, [detail], []).run(_ctx())
    assert (result.success, result.detail) == (True, detail)


OK = {"nuevas": 1, "backfill_hasta": None, "backfill_completo": True}


def _renovaciones(monkeypatch, estados: list[str]) -> list[str]:
    """Answer each `renovar` with the next state; returns the refused tokens it was called with."""
    pedidas: list[str] = []

    def renovar(session_factory, config, *, rechazado, now, transport, alertar):
        pedidas.append(rechazado)
        return renovacion.Resultado(estados.pop(0))

    monkeypatch.setattr(module.renovacion, "renovar", renovar)
    return pedidas


def test_a_refused_token_is_renewed_and_the_sync_resumes_in_the_same_run(monkeypatch) -> None:
    alerts: list[str] = []
    outcomes: list = [AnuraTokenError("token", status=400), dict(OK)]
    pedidas = _renovaciones(monkeypatch, [renovacion.RENOVADA])

    result = _handler(monkeypatch, outcomes, alerts).run(_ctx())

    assert (result.success, result.detail) == (True, {**OK, "acceso_renovado_at": NOW.isoformat()})
    assert pedidas == ["offline-refresh-secret"]
    assert (outcomes, alerts) == ([], [])  # both syncs ran; a renewal that works tells nobody


def test_while_it_cannot_renew_it_does_not_call_anura_and_resumes_when_it_can(monkeypatch) -> None:
    outcomes: list = [AnuraTokenError("token", status=400), dict(OK)]
    estados = [renovacion.FALLO, renovacion.ESPERA, renovacion.DETENIDA, renovacion.YA_RENOVADA]
    _renovaciones(monkeypatch, estados)
    handler = _handler(monkeypatch, outcomes, [])

    first = handler.run(_ctx())
    assert (first.success, first.error) == (False, "Anura token: HTTP 400")
    for estado in (renovacion.ESPERA, renovacion.DETENIDA):
        assert handler.run(_ctx()).detail == {"skipped": "anura_token_refused", "renovacion": estado}
    assert len(outcomes) == 1  # the waiting runs never reached Anura
    assert handler.run(_ctx()).success is True
    assert outcomes == []


def test_the_refused_token_is_tried_again_after_a_day(monkeypatch) -> None:
    # Anura may enable the client again: a plain refresh (never a new token) once a day finds out.
    outcomes: list = [AnuraTokenError("token", status=401), dict(OK)]
    _renovaciones(monkeypatch, [renovacion.DETENIDA])
    handler = _handler(monkeypatch, outcomes, [])
    handler.run(_ctx())
    monkeypatch.setattr(handler, "_now", lambda: NOW + timedelta(hours=24))
    ctx = WorkerContext(deadline=NOW + timedelta(hours=24, seconds=240))
    assert handler.run(ctx).success is True


def test_a_development_environment_never_requests_a_token(monkeypatch) -> None:
    pedidas = _renovaciones(monkeypatch, [])
    handler = _handler(monkeypatch, [AnuraTokenError("token", status=400)], [])
    monkeypatch.setattr(module, "settings", SimpleNamespace(**{**vars(CONFIGURED), "is_dev_or_test": True}))
    assert handler.run(_ctx()).success is False
    assert pedidas == []


def test_a_transient_error_is_retried_on_the_next_run_without_an_alert(monkeypatch) -> None:
    alerts: list[str] = []
    outcomes: list = [AnuraError("cdrs", status=502), {"nuevas": 0, "backfill_hasta": None, "backfill_completo": True}]
    handler = _handler(monkeypatch, outcomes, alerts)

    first = handler.run(_ctx())
    second = handler.run(_ctx())

    assert (first.success, first.error) == (False, "Anura cdrs: HTTP 502")
    assert second.success is True
    assert alerts == []


def test_a_rate_limited_token_backs_off_to_the_next_run_and_alerts_only_if_it_persists(monkeypatch) -> None:
    alerts: list[str] = []
    limite = module.RATE_LIMIT_ALERTA_CORRIDAS
    ok = {"nuevas": 0, "backfill_hasta": None, "backfill_completo": True}
    outcomes: list = [AnuraRateLimitError("token", status=429) for _ in range(limite - 1)] + [ok]
    outcomes += [AnuraRateLimitError("token", status=429) for _ in range(limite + 2)] + [ok]
    handler = _handler(monkeypatch, outcomes, alerts)

    # Fewer rate-limited runs in a row than the limit: retried every run, no alert, polling never stops.
    first = [handler.run(_ctx()) for _ in range(limite)]
    assert [r.success for r in first] == [False] * (limite - 1) + [True]
    assert first[0].error == "Anura token: HTTP 429"
    assert alerts == []

    # It persists: one alert when it reaches the limit, none after, and every run still reaches Anura.
    second = [handler.run(_ctx()) for _ in range(limite + 3)]
    assert [r.success for r in second] == [False] * (limite + 2) + [True]
    assert outcomes == []
    assert len(alerts) == 1
    assert "429" in alerts[0] and "offline-refresh-secret" not in alerts[0]
    assert "ANURA_REFRESH_TOKEN" not in alerts[0]  # the token is fine: nothing to replace


def test_an_unexpected_error_reports_its_type_only(monkeypatch) -> None:
    outcomes: list = [ValueError("1123456789 Cliente Uno")]
    result = _handler(monkeypatch, outcomes, []).run(_ctx())
    assert (result.success, result.error) == (False, "ValueError")
