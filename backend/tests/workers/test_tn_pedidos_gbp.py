"""`tienda_nube.orders_gbp` (tn-pedidos-gbp): every 5 minutes, one bounded run of the sender, one at a time across
processes. With the switch OFF it makes no GBP call. A failure reports only the exception class."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from app.services.tn_pedidos_gbp.envio import EnvioSummary
from app.workers.context import WorkerContext
from app.workers.handlers import tn_pedidos_gbp
from app.workers.handlers.tn_pedidos_gbp import handler
from app.workers.registry import REGISTRY


def ctx(*, stop=lambda: False, seconds: int = 120) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=seconds), stop_requested=stop)


@pytest.fixture()
def worker_db(db, monkeypatch):
    @contextmanager
    def _background_db():
        yield db

    monkeypatch.setattr(tn_pedidos_gbp, "get_background_db", _background_db)
    return db


def test_it_runs_every_5_minutes_and_is_schedule_only() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.orders_gbp"
    assert handler.interval == timedelta(minutes=5)
    assert handler.run_at_local is None
    assert handler.channels == ()


def test_with_the_switch_off_the_run_reports_it_and_calls_nothing(worker_db, monkeypatch) -> None:
    def no_gbp(*args, **kwargs):
        raise AssertionError("GBP must not be called with the switch off")

    monkeypatch.setattr(tn_pedidos_gbp.envio, "credencial_de_canal", no_gbp)

    result = handler.run(ctx())

    assert result.success is True
    assert result.detail["enabled"] is False


def test_a_run_reports_the_summary(worker_db, monkeypatch) -> None:
    async def fake(db, **kwargs):
        return EnvioSummary(created=2, uncertain=1)

    monkeypatch.setattr(tn_pedidos_gbp, "run_envio", fake)

    result = handler.run(ctx())

    assert result.success is True
    assert (result.detail["created"], result.detail["uncertain"]) == (2, 1)


def test_a_stopping_worker_runs_nothing(worker_db) -> None:
    result = handler.run(ctx(stop=lambda: True))

    assert result.detail == {"skipped": "stopping"}


def test_a_failure_is_reported_without_its_text(worker_db, monkeypatch) -> None:
    async def boom(db, **kwargs):
        raise RuntimeError("contact: someone@example.com")

    monkeypatch.setattr(tn_pedidos_gbp, "run_envio", boom)

    result = handler.run(ctx())

    assert result.success is False
    assert result.error == "RuntimeError"


@pytest.mark.parametrize("falla", [False, True])
def test_the_afip_client_is_closed_before_the_run_loop_ends(worker_db, monkeypatch, falla) -> None:
    """ARCA's shared HTTP client belongs to the run's event loop: left open, the next run would fail on it."""
    loops: list[asyncio.AbstractEventLoop] = []

    async def fake(db, **kwargs):
        loops.append(asyncio.get_running_loop())
        if falla:
            raise RuntimeError("boom")
        return EnvioSummary()

    async def cerrar() -> None:
        loops.append(asyncio.get_running_loop())

    monkeypatch.setattr(tn_pedidos_gbp, "run_envio", fake)
    monkeypatch.setattr("app.services.afip_service.cerrar_http_client", cerrar)

    assert handler.run(ctx()).success is not falla

    assert len(loops) == 2 and loops[0] is loops[1]
