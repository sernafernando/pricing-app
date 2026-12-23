"""A legajo created, edited or left after the daily 03:25 run reaches Odoo the same day (L-cumple, #2604 B1).

`odoo.cumpleanos` is a daily job; a legajo change marks it `requested` in `worker_job_state` and wakes the worker on
`worker_jobs`. The runtime runs a requested job on its next pass whatever its schedule, and clears the flag only after
a successful run, so the request is not lost when the daily slot already passed. Invented data only.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.services.odoo import cumpleanos
from app.workers.context import WorkerContext
from app.workers.handlers.odoo_cumpleanos import RUN_LOCK_KEY, OdooCumpleanosHandler
from app.workers.runtime import WorkerRuntime

# 15:00 in Buenos Aires: today's 03:25 slot already passed.
AHORA = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(timezone.utc) + timedelta(seconds=60))


@pytest.fixture(autouse=True)
def _empty_job_state(request) -> None:
    if "pg_worker_engine" in request.fixturenames:
        with request.getfixturevalue("pg_worker_engine").begin() as conn:
            conn.execute(text("DELETE FROM worker_job_state"))


@pytest.mark.postgres
def test_a_legajo_change_after_the_daily_slot_runs_the_sync_the_same_day(monkeypatch, pg_worker_engine) -> None:
    session_factory = sessionmaker(bind=pg_worker_engine, autocommit=False, autoflush=False)
    monkeypatch.setattr("app.core.database.SessionLocal", session_factory)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", 77)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", "odookey-SYS-test")
    sincronizados: list[date] = []
    handler = OdooCumpleanosHandler(
        personas=lambda db: [],
        sincronizar=lambda gente, hoy: sincronizados.append(hoy) or {"creados": 0, "borrados": 0},
        hoy=lambda: date(2026, 12, 10),
    )
    runtime = WorkerRuntime(registry=[handler], direct_url=None, clock=lambda: AHORA)
    with pg_worker_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO worker_job_state (name, last_run_at, last_success_at) VALUES (:n, :t, :t)"),
            {"n": handler.name, "t": AHORA - timedelta(hours=11)},  # today's 03:25 run
        )

    runtime.drain_once(AHORA)
    assert sincronizados == []  # nothing pending: the daily run is done

    db = session_factory()
    try:
        cumpleanos.notificar(db)  # what the legajo create / edit / leave endpoints do in their transaction
        db.commit()
    finally:
        db.close()
    runtime.drain_once(AHORA)

    assert sincronizados == [date(2026, 12, 10)]
    with pg_worker_engine.connect() as conn:
        estado = conn.execute(text("SELECT state FROM worker_job_state WHERE name = :n"), {"n": handler.name}).scalar()
    assert estado is None  # the request is cleared only after the successful run


@pytest.mark.postgres
def test_a_legajo_change_during_the_odoo_calls_is_not_lost(monkeypatch, pg_worker_engine) -> None:
    session_factory = sessionmaker(bind=pg_worker_engine, autocommit=False, autoflush=False)
    monkeypatch.setattr("app.core.database.SessionLocal", session_factory)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", 77)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", "odookey-SYS-test")
    rondas: list[int] = []

    def sincronizar(gente, hoy):
        rondas.append(1)
        if len(rondas) == 1:  # a legajo is edited while the first round talks to Odoo
            db = session_factory()
            try:
                cumpleanos.notificar(db)
                db.commit()
            finally:
                db.close()
        return {"creados": 0, "borrados": 0}

    handler = OdooCumpleanosHandler(personas=lambda db: [], sincronizar=sincronizar, hoy=lambda: date(2026, 12, 10))
    # Real clock: the handler checks its deadline against the wall clock between rounds.
    ahora = datetime.now(timezone.utc)
    runtime = WorkerRuntime(registry=[handler], direct_url=None, clock=lambda: ahora)
    db = session_factory()
    try:
        cumpleanos.notificar(db)
        db.commit()
    finally:
        db.close()

    runtime.drain_once(ahora)

    assert len(rondas) == 2  # the change during round 1 got its own round in the same pass


@pytest.mark.postgres
def test_a_second_worker_skips_while_another_run_holds_the_lock(monkeypatch, pg_worker_engine) -> None:
    # Two workers share the operator key: the second must not sweep a series the first is still linking.
    session_factory = sessionmaker(bind=pg_worker_engine, autocommit=False, autoflush=False)
    monkeypatch.setattr("app.core.database.SessionLocal", session_factory)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", 77)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", "odookey-SYS-test")
    rondas: list[int] = []
    handler = OdooCumpleanosHandler(
        personas=lambda db: [],
        sincronizar=lambda gente, hoy: rondas.append(1) or {"creados": 0, "borrados": 0},
        hoy=lambda: date(2026, 12, 10),
    )
    with pg_worker_engine.connect() as otro:
        otro.execute(text("SELECT pg_advisory_lock(:key)"), {"key": RUN_LOCK_KEY})
        resultado = handler.run(_ctx())
        otro.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK_KEY})
    # A failure, so the runtime keeps `requested` for the next pass.
    assert (resultado.success, resultado.detail, rondas) == (False, {"skipped": "locked"}, [])

    assert handler.run(_ctx()).success  # free again: it runs and releases the lock
    assert rondas == [1]
    with pg_worker_engine.connect() as otro:
        assert otro.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK_KEY}).scalar()
        otro.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK_KEY})


@pytest.mark.postgres
def test_the_lock_survives_odoo_calls_longer_than_the_idle_in_transaction_kill(monkeypatch, pg_worker_engine) -> None:
    # Production sessions get `idle_in_transaction_session_timeout` on checkout (120 s); here 1 s, and Odoo takes 1.5 s.
    def corto(dbapi_conn, record, proxy) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("SET idle_in_transaction_session_timeout = '1s'")
        cursor.close()

    event.listen(pg_worker_engine, "checkout", corto)
    try:
        session_factory = sessionmaker(bind=pg_worker_engine, autocommit=False, autoflush=False)
        monkeypatch.setattr("app.core.database.SessionLocal", session_factory)
        monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", 77)
        monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", "odookey-SYS-test")
        tomado_durante: list[bool] = []

        def sincronizar(gente, hoy):
            time.sleep(1.5)
            with pg_worker_engine.connect() as otro:  # still held: a second worker could not take it
                tomado_durante.append(
                    not otro.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK_KEY}).scalar()
                )
            return {"creados": 0, "borrados": 0}

        handler = OdooCumpleanosHandler(personas=lambda db: [], sincronizar=sincronizar, hoy=lambda: date(2026, 12, 10))
        assert handler.run(_ctx()).success
        assert tomado_durante == [True]
    finally:
        event.remove(pg_worker_engine, "checkout", corto)
