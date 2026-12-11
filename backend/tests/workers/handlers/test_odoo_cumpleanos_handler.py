"""`odoo.cumpleanos` (L-cumple): every day at 03:25 as the full reconcile, and the same day on request when a file
changes (the runtime's `requested` flag, see test_odoo_cumpleanos_runtime.py). Invented data; Odoo is never reached
(the sync is injected)."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.core.config import settings
from app.services.odoo.rpc import OdooNoResponde
from app.workers.context import WorkerContext
from app.workers.handlers import odoo_cumpleanos as odoo_cumpleanos_handler
from app.workers.handlers.odoo_cumpleanos import OdooCumpleanosHandler
from app.workers.registry import REGISTRY

KEY = "odookey-SYS-11111111111111111111111111111111"


class _Sesion:
    """A fake background session that records whether it is still open."""

    abierta = False

    @contextmanager
    def __call__(self):
        _Sesion.abierta = True
        try:
            yield "db"
        finally:
            _Sesion.abierta = False


_sesion = _Sesion()
GENTE = [(10, "Ana", "Demo", date(1990, 3, 15))]


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=60))


@pytest.fixture()
def sistema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", 77)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", KEY)
    # No database in these unit tests: the run lock is free (the real one is in test_odoo_cumpleanos_runtime.py).
    monkeypatch.setattr(odoo_cumpleanos_handler, "_bloqueo_pg", lambda: nullcontext(True))


def test_it_is_registered_daily_and_without_a_channel_of_its_own() -> None:
    # A legajo change asks for a run through the `requested` flag (see test_odoo_cumpleanos_runtime.py).
    handler = next(h for h in REGISTRY if h.name == "odoo.cumpleanos")
    assert handler.channels == ()
    assert handler.run_at_local == time(3, 25)
    assert handler.interval is None


def test_it_reads_the_files_then_syncs_odoo_with_the_session_closed(sistema) -> None:
    leidos, sincronizados = [], []

    def personas(db):
        assert _Sesion.abierta
        leidos.append(db)
        return GENTE

    def sincronizar(gente, hoy):
        assert not _Sesion.abierta, "the DB session must be closed during the Odoo calls"
        sincronizados.append((gente, hoy))
        return {"creados": 2, "editados": 1, "borrados": 0}

    handler = OdooCumpleanosHandler(
        pedidos=lambda db: 0,
        personas=personas,
        sincronizar=sincronizar,
        session_factory=_sesion,
        hoy=lambda: date(2026, 12, 10),
    )
    resultado = handler.run(_ctx())
    assert (resultado.success, resultado.detail) == (True, {"creados": 2, "editados": 1, "borrados": 0})
    assert leidos == ["db"]
    assert sincronizados == [(GENTE, date(2026, 12, 10))]


def test_without_the_system_key_it_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", None)
    handler = OdooCumpleanosHandler(
        pedidos=lambda db: 0,
        personas=lambda db: pytest.fail("must not read"),
        sincronizar=lambda gente, hoy: pytest.fail("must not sync"),
        session_factory=_sesion,
    )
    resultado = handler.run(_ctx())
    assert (resultado.success, resultado.detail) == (True, {"skipped": "odoo_sistema_not_configured"})


def test_an_odoo_failure_is_reported_by_type_and_operation_only(sistema) -> None:
    def sincronizar(gente, hoy):
        raise OdooNoResponde("calendar.event.search_read", f"connection error {KEY}")

    resultado = OdooCumpleanosHandler(
        pedidos=lambda db: 0, personas=lambda db: GENTE, sincronizar=sincronizar, session_factory=_sesion
    ).run(_ctx())
    assert resultado.success is False
    assert resultado.error == "OdooNoResponde: calendar.event.search_read"
    assert KEY not in str(resultado)


def test_a_request_that_arrives_during_the_odoo_calls_runs_the_sync_again(sistema) -> None:
    # The runtime clears `requested` after the run: a file changed while Odoo was being called would wait a day.
    contador = iter([1, 2, 2, 2])  # before round 1, after it (changed), before round 2, after it (stable)
    rondas: list[int] = []
    handler = OdooCumpleanosHandler(
        pedidos=lambda db: next(contador),
        personas=lambda db: GENTE,
        sincronizar=lambda gente, hoy: rondas.append(1) or {"creados": 1, "borrados": 0},
        session_factory=_sesion,
        hoy=lambda: date(2026, 12, 10),
    )
    resultado = handler.run(_ctx())
    assert len(rondas) == 2
    assert (resultado.success, resultado.detail) == (True, {"creados": 2, "borrados": 0})


def test_requests_that_keep_coming_stop_after_three_rounds_and_stay_requested(sistema) -> None:
    # success=False keeps the runtime's `requested` flag, so the next pass picks the latest changes up.
    contador = iter(range(100))
    rondas: list[int] = []
    handler = OdooCumpleanosHandler(
        pedidos=lambda db: next(contador),
        personas=lambda db: GENTE,
        sincronizar=lambda gente, hoy: rondas.append(1) or {"creados": 0, "borrados": 0},
        session_factory=_sesion,
    )
    resultado = handler.run(_ctx())
    assert len(rondas) == 3
    assert not resultado.success
    assert resultado.error == "requests kept arriving"


def test_a_run_past_its_deadline_starts_no_new_round_and_keeps_the_request(sistema) -> None:
    contador = iter(range(100))  # requests keep arriving
    rondas: list[int] = []
    handler = OdooCumpleanosHandler(
        pedidos=lambda db: next(contador),
        personas=lambda db: GENTE,
        sincronizar=lambda gente, hoy: rondas.append(1) or {"creados": 0, "borrados": 0},
        session_factory=_sesion,
    )
    vencido = WorkerContext(deadline=datetime.now(UTC) - timedelta(seconds=1))
    resultado = handler.run(vencido)
    assert len(rondas) == 1
    assert (resultado.success, resultado.error) == (False, "deadline")
