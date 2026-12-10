"""`whatsapp.reconcile`: the WAHA safety-net poll, in its own thread on the main worker (no cron)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.services.whatsapp.waha_client import WahaError
from app.workers.context import WorkerContext
from app.workers.handlers import whatsapp_reconcile as module
from app.workers.handlers.whatsapp_reconcile import HANDLER_NAME, WhatsappReconcileHandler, reconcile
from app.workers.registry import REGISTRY

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=NOW + timedelta(seconds=240))


def test_registered_on_the_main_worker_in_its_own_thread() -> None:
    assert reconcile in REGISTRY
    assert reconcile.name == HANDLER_NAME == "whatsapp.reconcile"
    assert reconcile.interval == timedelta(minutes=5)
    assert reconcile.channels == ()
    assert reconcile.run_at_local is None
    assert reconcile.own_thread is True
    assert reconcile.deadline_seconds == 240


def test_without_waha_settings_it_does_nothing(monkeypatch) -> None:
    monkeypatch.setattr(module, "settings", SimpleNamespace(WAHA_URL=None, WAHA_API_KEY=None))
    handler = WhatsappReconcileHandler(client_factory=lambda: (_ for _ in ()).throw(AssertionError("no client")))
    result = handler.run(_ctx())
    assert (result.success, result.detail) == (True, {"skipped": "waha_not_configured"})


def test_each_active_phone_is_reconciled_and_errors_say_only_the_status(monkeypatch) -> None:
    monkeypatch.setattr(module, "settings", SimpleNamespace(WAHA_URL="https://waha.test", WAHA_API_KEY="k"))
    monkeypatch.setattr(module, "_active_phones", lambda session_factory, now: [(1, "Ventas_General"), (2, "Otro")])
    done = []

    def fake_reconcile(session_factory, client, phone_id, *, now, should_stop):
        done.append(phone_id)
        if phone_id == 2:
            raise WahaError("messages", status=401)
        return {"inserted": 3, "pages": 1, "complete": True}

    monkeypatch.setattr(module, "reconcile_phone", fake_reconcile)
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    handler = WhatsappReconcileHandler(client_factory=lambda: client, now=lambda: NOW)
    result = handler.run(_ctx())
    assert done == [1, 2]
    assert client.closed is True
    assert result.success is False
    assert result.detail == {
        "Ventas_General": {"inserted": 3, "pages": 1, "complete": True},
        "Otro": {"error": "WAHA messages: HTTP 401"},
    }
    assert result.error == "Otro: WAHA messages: HTTP 401"


def test_an_unexpected_error_reports_its_type_only(monkeypatch) -> None:
    monkeypatch.setattr(module, "settings", SimpleNamespace(WAHA_URL="https://waha.test", WAHA_API_KEY="k"))
    monkeypatch.setattr(module, "_active_phones", lambda session_factory, now: [(1, "Ventas_General")])

    def boom(*args, **kwargs):
        raise ValueError("a customer's message text must never reach the logs")

    monkeypatch.setattr(module, "reconcile_phone", boom)
    result = WhatsappReconcileHandler(client_factory=lambda: object(), now=lambda: NOW).run(_ctx())
    assert result.detail == {"Ventas_General": {"error": "ValueError"}}
    assert "text" not in (result.error or "")
