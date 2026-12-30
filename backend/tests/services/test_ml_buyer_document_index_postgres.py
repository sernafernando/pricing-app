"""Migration `20270229_ml_buyer_document_index`: the indexes the models declare, built while a long read of another table
is open, and built again over an invalid one."""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text

from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.mercadolibre_user_data import MercadoLibreUserData
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

REVISION = "20270229_ml_buyer_document_index"


def _module():
    path = Path(__file__).parents[2] / "alembic" / "versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location(f"{REVISION}_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_module(), step)()


def _indexes(engine: Engine) -> dict[str, str]:
    sql = """SELECT c.relname, pg_get_indexdef(c.oid) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
             WHERE c.relnamespace = current_schema()::regnamespace AND i.indisvalid AND c.relname = ANY(:names)"""
    with engine.connect() as conn:
        return dict(conn.execute(text(sql), {"names": sorted(_module().INDEXES)}).tuples().all())


@pytest.fixture()
def pg() -> Iterator[Engine]:
    tables = [MercadoLibreUserData.__table__, MercadoLibreOrderHeader.__table__]
    with throwaway_schema("ml_buyer_document", tables) as engine:
        yield engine


def test_it_builds_the_indexes_of_the_models_again_and_undoes_them(pg: Engine) -> None:
    of_the_models = _indexes(pg)
    assert set(of_the_models) == set(_module().INDEXES)
    _step(pg, "downgrade")
    assert _indexes(pg) == {}
    _step(pg, "upgrade")
    _step(pg, "upgrade")
    assert _indexes(pg) == of_the_models


def test_an_invalid_index_is_built_again(pg: Engine) -> None:
    name = "ix_tb_mercadolibre_orders_header_mluser_id"
    with pg.begin() as conn:
        conn.execute(text(f"UPDATE pg_index SET indisvalid = false WHERE indexrelid = '{name}'::regclass"))
    assert name not in _indexes(pg)
    _step(pg, "upgrade")
    assert name in _indexes(pg)


def test_it_waits_for_a_long_read_of_another_table(pg: Engine) -> None:
    _step(pg, "downgrade")
    reading = threading.Event()

    def read() -> None:
        with pg.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            conn.execute(text("SELECT count(*) FROM pg_class"))
            reading.set()
            conn.execute(text("SELECT pg_sleep(6)"))

    reader = threading.Thread(target=read)
    reader.start()
    try:
        assert reading.wait(5)
        _step(pg, "upgrade")
    finally:
        reader.join()
    assert set(_indexes(pg)) == set(_module().INDEXES)
