"""Verify #2751 (a): two drains of the TN push outbox never overlap (`empuje.DRENAJE_LOCK_KEY`), so an item
re-enqueued while one drain pushes it is never pushed by a second drain at the same time. Real PostgreSQL, two
threads, the overlap forced with events."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.tn_vinculaciones import TnPushPendiente
from app.services.tn_vinculaciones import empuje

pytestmark = pytest.mark.postgres


def _drenar(engine, seguir=lambda: True) -> empuje.Drenaje:
    with Session(engine) as db:
        return empuje.drenar(db, habilitado=False, nuevo_cliente=lambda: None, seguir=seguir)


def test_a_second_drain_skips_while_the_first_one_runs(vinc_pg) -> None:
    dentro, soltar = threading.Event(), threading.Event()
    resultados: dict[str, empuje.Drenaje] = {}

    def seguir_primero() -> bool:
        dentro.set()
        assert soltar.wait(10)
        return True

    primero = threading.Thread(target=lambda: resultados.update(primero=_drenar(vinc_pg, seguir_primero)))
    primero.start()
    try:
        assert dentro.wait(10)  # the first drain holds the lock and is inside its loop
        resultados["segundo"] = _drenar(vinc_pg)
    finally:
        soltar.set()
        primero.join(10)

    assert resultados["segundo"].detenido == "drenaje_en_curso"
    assert resultados["segundo"].items == 0
    assert resultados["primero"].detenido is None


def test_the_lock_is_released_after_a_drain_and_after_a_failing_one(vinc_pg) -> None:
    def roto() -> bool:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        _drenar(vinc_pg, roto)

    assert _drenar(vinc_pg).detenido is None
    with vinc_pg.connect() as conn:
        assert conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": empuje.DRENAJE_LOCK_KEY}).scalar()
        conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": empuje.DRENAJE_LOCK_KEY})


def test_a_held_lock_leaves_the_due_rows_untouched(vinc_pg) -> None:
    vencido = datetime.now(UTC) - timedelta(minutes=1)
    with Session(vinc_pg) as db:
        db.add(TnPushPendiente(item_id=10, token="t1", motivo="prueba", intentos=0, proximo_intento_at=vencido))
        db.commit()
    with vinc_pg.connect() as otro:
        assert otro.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": empuje.DRENAJE_LOCK_KEY}).scalar()
        try:
            drenaje = _drenar(vinc_pg)
        finally:
            otro.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": empuje.DRENAJE_LOCK_KEY})

    assert drenaje.detenido == "drenaje_en_curso"
    with Session(vinc_pg) as db:
        fila = db.get(TnPushPendiente, 10)
        assert (fila.token, fila.intentos) == ("t1", 0)
        assert fila.proximo_intento_at <= datetime.now(UTC)
