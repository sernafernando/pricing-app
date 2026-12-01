"""Migration `20261201_costo_si_dirty_bom_desde` on a real Postgres.

Prod 2026-12-01 (#2406): a combo's bill of materials changed and nothing followed (21 ML lines of 7 notebook variants
kept the old sum). `costo_si_dirty.bom_desde` marks a combo queued by its bill of materials. The schema the model
creates is what this upgrade leaves; queued rows keep their meaning."""

from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import date
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text

from app.models.costo_si import CostoSiDirty
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_VERSIONS = os.path.join(_BACKEND, "alembic", "versions")
_REVISION = "20261201_costo_si_dirty_bom_desde"


def _module():
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", os.path.join(_VERSIONS, f"{_REVISION}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    """A throwaway schema (first on `search_path`) with `costo_si_dirty` as the model declares it."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"csd_bom_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            CostoSiDirty.__table__.create(bind=conn)
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _columnas(engine: Engine) -> list:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'costo_si_dirty' AND table_schema = current_schema() ORDER BY ordinal_position"
            )
        ).all()


def test_revises_the_main_head_and_is_the_only_head() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20261201_costo_si_override")
    script = ScriptDirectory.from_config(Config(os.path.join(_BACKEND, "alembic.ini")))
    assert len(script.get_heads()) == 1


@pytest.mark.postgres
def test_upgrade_leaves_the_models_columns_and_is_idempotent(engine: Engine) -> None:
    del_modelo = _columnas(engine)
    assert ("bom_desde", "date", "YES", None) in del_modelo

    _step(engine, "downgrade")
    assert [c[0] for c in _columnas(engine)] == ["item_id", "desde", "enqueued_at", "attempts", "last_error"]
    _step(engine, "upgrade")
    _step(engine, "upgrade")

    assert sorted(_columnas(engine)) == sorted(del_modelo)


@pytest.mark.postgres
def test_queued_rows_survive_both_ways_with_no_bill_of_materials_date(engine: Engine) -> None:
    _step(engine, "downgrade")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO costo_si_dirty (item_id, desde) VALUES (1, DATE '2026-11-01'), (2, NULL)"))

    _step(engine, "upgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT item_id, desde, bom_desde FROM costo_si_dirty ORDER BY 1")).all() == [
            (1, date(2026, 11, 1), None),
            (2, None, None),
        ]
    with engine.begin() as conn:
        conn.execute(text("UPDATE costo_si_dirty SET bom_desde = DATE '2026-10-01' WHERE item_id = 2"))

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT item_id, desde FROM costo_si_dirty ORDER BY 1")).all() == [
            (1, date(2026, 11, 1)),
            (2, None),
        ]
