"""Verify #2751 (a): two drains of the TN push outbox never overlap (`empuje.DRENAJE_LOCK_KEY`), so an item
re-enqueued while one drain pushes it is never pushed by a second drain at the same time. Real PostgreSQL, two
threads, the overlap forced with events. The lock lives on its own DIRECT connection (`DATABASE_URL_DIRECT`, never the
pooled PgBouncer one, where a session lock leaks across transactions)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.models.tn_vinculaciones import TnPushPendiente
from app.services.tn_vinculaciones import empuje
from tests.conftest import POSTGRES_TEST_URL

pytestmark = pytest.mark.postgres

# `pg_locks` lists the whole server: every xdist worker has its own database there.
CANDADO = text(
    "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND objid = :k AND granted "
    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
)


@pytest.fixture(autouse=True)
def _conexion_directa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", POSTGRES_TEST_URL)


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


def test_the_lock_is_held_on_a_connection_of_its_own_not_the_drains_session(vinc_pg) -> None:
    vistos: dict[str, object] = {}
    with Session(vinc_pg) as db:
        vistos["sesion"] = db.execute(text("SELECT pg_backend_pid()")).scalar()

        def seguir() -> bool:
            with vinc_pg.connect() as otro:
                vistos["candado"] = otro.execute(CANDADO, {"k": empuje.DRENAJE_LOCK_KEY}).scalars().all()
            return False

        empuje.drenar(db, habilitado=False, nuevo_cliente=lambda: None, seguir=seguir)

    assert len(vistos["candado"]) == 1
    assert vistos["candado"][0] != vistos["sesion"]
    with vinc_pg.connect() as otro:
        assert otro.execute(CANDADO, {"k": empuje.DRENAJE_LOCK_KEY}).scalars().all() == []


def test_a_failing_drain_closes_its_lock_connection_and_frees_the_lock(vinc_pg, monkeypatch) -> None:
    def roto() -> bool:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        _drenar(vinc_pg, roto)

    with vinc_pg.connect() as otro:
        assert otro.execute(CANDADO, {"k": empuje.DRENAJE_LOCK_KEY}).scalars().all() == []


def test_the_same_key_held_in_another_database_is_not_seen_as_the_drains(vinc_pg) -> None:
    """What another xdist worker does in its own database of the same server. Shared: two runs may hold it at once."""
    vistos: list[int] = []

    def seguir() -> bool:
        with vinc_pg.connect() as otro:
            vistos.extend(otro.execute(CANDADO, {"k": empuje.DRENAJE_LOCK_KEY}).scalars())
        return False

    ajena = create_engine(make_url(POSTGRES_TEST_URL).set(database="postgres"), poolclass=NullPool)
    with ajena.connect() as otra_base:
        otra_base.execute(text("SELECT pg_advisory_lock_shared(:k)"), {"k": empuje.DRENAJE_LOCK_KEY})
        de_otra_base = otra_base.execute(text("SELECT pg_backend_pid()")).scalar()
        assert _drenar(vinc_pg, seguir).detenido != "drenaje_en_curso"
        with vinc_pg.connect() as otro:
            despues = otro.execute(CANDADO, {"k": empuje.DRENAJE_LOCK_KEY}).scalars().all()

    assert len(vistos) == 1 and vistos[0] != de_otra_base
    assert despues == []


def test_without_a_direct_url_nothing_is_drained(vinc_pg, monkeypatch) -> None:
    monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", None)
    vencido = datetime.now(UTC) - timedelta(minutes=1)
    with Session(vinc_pg) as db:
        db.add(TnPushPendiente(item_id=10, token="t1", motivo="prueba", intentos=0, proximo_intento_at=vencido))
        db.commit()

    drenaje = _drenar(vinc_pg)

    assert drenaje.detenido == "sin_conexion_directa"
    with Session(vinc_pg) as db:
        assert db.get(TnPushPendiente, 10).token == "t1"


def test_the_lock_uses_the_direct_url_with_no_pool_never_the_pgbouncer_engine(vinc_pg, monkeypatch) -> None:
    """Through PgBouncer (transaction mode) a session lock stays on whatever server connection ran it: it leaks after
    a commit and the unlock may land elsewhere. The lock's engine must be DATABASE_URL_DIRECT with no pool, so closing
    the connection ends the server session and frees the lock whatever happened."""
    creados: list[tuple[str, object]] = []

    def espia(url, **kwargs):
        creados.append((str(url), kwargs.get("poolclass")))
        return create_engine(url, **kwargs)

    monkeypatch.setattr(empuje, "create_engine", espia)

    _drenar(vinc_pg)

    assert creados == [(POSTGRES_TEST_URL, NullPool)]


def test_a_bulk_push_refuses_while_a_drain_holds_the_lock(vinc_pg, monkeypatch) -> None:
    """L-bulk: the bulk "Empujar ahora" takes the drain's lock, so it never pushes at the same time as a drain."""
    from app.services.tn_vinculaciones.correcciones import CorreccionError

    monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", True)
    with vinc_pg.connect() as otro:
        assert otro.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": empuje.DRENAJE_LOCK_KEY}).scalar()
        try:
            with Session(vinc_pg) as db, pytest.raises(CorreccionError) as error:
                empuje.empujar_varios(db, None, motivo="prueba", usuario_id=1, cliente=None)
        finally:
            otro.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": empuje.DRENAJE_LOCK_KEY})

    assert (error.value.status, error.value.mensaje) == (409, empuje.EN_CURSO)
