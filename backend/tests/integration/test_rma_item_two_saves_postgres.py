"""Two saves of the same RMA case item at once (a second click on "sent to the depot" before the first one answers, or
two people): the second waits for the first and works on what it left. 26/12: it ended in an error 500, duplicate key
in rma_control_deposito_items. On Postgres, for its locks. Invented data."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.operador import Operador
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_historial import RmaCasoHistorial
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_control_deposito_item import ControlDepoItem
from app.models.rma_seguimiento_opcion import RmaSeguimientoOpcion
from app.models.rol import Rol
from app.models.transporte import Transporte
from app.models.usuario import Usuario
from app.routers import rma_seguimiento as rma
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

PARENTS = ("proveedores", "proveedor_direcciones", "pedidos_compra", "ventas_pedidos")
STUBS = [f"CREATE TABLE {t} (id BIGINT PRIMARY KEY)" for t in PARENTS]
MODELS = (
    Rol,
    Usuario,
    RmaSeguimientoOpcion,
    Logistica,
    Transporte,
    Operador,
    EtiquetaEnvio,
    RmaCaso,
    RmaCasoItem,
    RmaCasoHistorial,
    ControlDepoItem,
)
# Sessions with autoflush off, as the app opens them: with it on, the UPDATE of the item hides the clash.
SENT = {"enviado_fisicamente_deposito": True}


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("rma_two_saves", [m.__table__ for m in MODELS], STUBS) as engine:
        with sessionmaker(bind=engine)() as session:
            rol = Rol(codigo="DEMO", nombre="Demo")
            session.add(rol)
            session.flush()
            session.add_all([Usuario(id=i, username=f"demo{i}", nombre=f"Demo {i}", rol_id=rol.id) for i in (1, 2)])
            session.commit()
        yield engine


@pytest.fixture()
def db(pg: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setattr(rma, "_check_permiso", lambda *_: None)
    with sessionmaker(bind=pg, autoflush=False)() as session:
        yield session
        session.rollback()
    with pg.begin() as conn:
        conn.execute(text("TRUNCATE rma_casos CASCADE"))


@pytest.fixture()
def item(db: Session) -> tuple[int, int]:
    caso = RmaCaso(numero_caso="RMA-2026-0001")
    db.add(caso)
    db.flush()
    row = RmaCasoItem(
        caso_id=caso.id, serial_number="SERIE-1", ean="779", producto_desc="Producto", observaciones="old"
    )
    db.add(row)
    db.commit()
    return caso.id, row.id


def _save(session: Session, item: tuple[int, int], user_id: int, **fields: object) -> dict:
    return rma.actualizar_item(*item, rma.ItemUpdate(**fields), session, session.get(Usuario, user_id))


def _waits(pg: Engine, pids: list[int]) -> bool:
    """Whether the backend in `pids` gets to wait for another one. Only that backend: other tests run next to this."""
    with pg.connect() as conn:
        for _ in range(200):
            if pids and conn.scalar(text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": pids[0]}):
                return True
            time.sleep(0.05)
    return False


def _at_once(db: Session, pg: Engine, first: Callable[[Session], object], second: Callable[[Session], object]) -> list:
    """`second` runs while `first` has written and not committed. What `second` returned, or raised."""
    result: list = []
    pids: list[int] = []

    def run() -> None:
        with sessionmaker(bind=pg, autoflush=False)() as other:
            pids.append(other.scalar(text("SELECT pg_backend_pid()")))
            try:
                result.append(second(other))
            except Exception as exc:  # noqa: BLE001 - the test looks at it
                result.append(exc)

    thread = threading.Thread(target=run)
    commit = db.commit

    def commit_later() -> None:
        db.flush()
        thread.start()
        assert _waits(pg, pids), "the second one never met the first"
        commit()

    db.commit = commit_later
    try:
        first(db)
    finally:
        db.commit = commit
    thread.join(20)
    assert not thread.is_alive()
    db.expire_all()
    return result


def _history(db: Session, campo: str) -> list[tuple]:
    rows = db.query(RmaCasoHistorial).filter(RmaCasoHistorial.campo == campo).order_by(RmaCasoHistorial.id)
    return [(h.valor_anterior, h.valor_nuevo, h.usuario_id) for h in rows]


def test_sending_twice_at_once_answers_the_saved_item_and_makes_one_entry(db, pg, item) -> None:
    [second] = _at_once(db, pg, lambda s: _save(s, item, 1, **SENT), lambda s: _save(s, item, 2, **SENT))

    assert not isinstance(second, Exception), second
    assert (second["id"], second["enviado_fisicamente_deposito"]) == (item[1], True)
    assert [e.estado for e in db.query(ControlDepoItem)] == ["pendiente"]
    assert len(_history(db, "enviado_fisicamente_deposito")) == 1


def test_the_other_edit_of_the_second_save_is_kept(db, pg, item) -> None:
    [second] = _at_once(
        db, pg, lambda s: _save(s, item, 1, **SENT), lambda s: _save(s, item, 2, **SENT, observaciones="new")
    )

    assert not isinstance(second, Exception), second
    assert db.get(RmaCasoItem, item[1]).observaciones == "new"
    assert _history(db, "observaciones") == [("old", "new", 2)]


def test_putting_back_a_value_that_someone_is_changing_is_not_lost(db, pg, item) -> None:
    [second] = _at_once(
        db, pg, lambda s: _save(s, item, 1, observaciones="new"), lambda s: _save(s, item, 2, observaciones="old")
    )

    assert not isinstance(second, Exception), second
    assert db.get(RmaCasoItem, item[1]).observaciones == "old"
    assert _history(db, "observaciones") == [("old", "new", 1), ("new", "old", 2)]


def test_sending_again_an_old_one_while_it_is_scanned_does_not_deadlock(db, pg, item) -> None:
    """A scan has the entry and is about to write the item's history; the save has the item and wants the entry."""
    _save(db, item, 1, **SENT)
    entry = db.query(ControlDepoItem).one()
    entry.marcado_viejo = True
    db.commit()

    def scan(session: Session) -> None:
        entry.estado = "rma"
        session.commit()  # `_at_once` lets the save in here, with the entry taken

    def history_then_commit() -> None:
        db.add(RmaCasoHistorial(caso_id=item[0], caso_item_id=item[1], campo="scan", valor_nuevo="rma", usuario_id=1))
        db.flush()
        commit()

    commit, db.commit = db.commit, history_then_commit
    [second] = _at_once(db, pg, scan, lambda s: _save(s, item, 2, **SENT))

    assert not isinstance(second, Exception), second
    assert db.query(ControlDepoItem).one().estado == "rma"
