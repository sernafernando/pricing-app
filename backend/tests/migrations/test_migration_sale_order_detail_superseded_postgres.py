"""Migration `20261203_sale_order_detail_superseded` (odd/tasks/pedidos-doblados.md S1): adds the nullable
`tb_sale_order_detail.sod_superseded_at` flag, keeps every existing row live, and its downgrade drops only that column.

Runs the migration itself on a throwaway schema holding a bare stand-in of the table (its key, a qty and the
edit-tracking columns production already has). Invented data.
"""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261203_sale_order_detail_superseded"
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{_REVISION}.py")
_STUBS = [
    """CREATE TABLE tb_sale_order_detail (
        comp_id INTEGER NOT NULL, bra_id INTEGER NOT NULL, soh_id BIGINT NOT NULL, sod_id BIGINT NOT NULL,
        sod_qty NUMERIC(18, 6), sod_isediting BOOLEAN, sod_insertdate TIMESTAMP, sod_lastupdate TIMESTAMP,
        PRIMARY KEY (comp_id, bra_id, soh_id, sod_id)
    )""",
    "INSERT INTO tb_sale_order_detail (comp_id, bra_id, soh_id, sod_id, sod_qty) VALUES (1, 7, 880001, 101, 10),"
    " (1, 7, 880001, 111, 10)",
]


def _module():
    spec = importlib.util.spec_from_file_location("sale_order_detail_superseded_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_module(), step)()


def _columns(engine: Engine) -> dict[str, tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'tb_sale_order_detail'"
            )
        )
        return {name: (kind, nullable) for name, kind, nullable in rows}


def _scripts() -> ScriptDirectory:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    return ScriptDirectory.from_config(config)


@pytest.fixture()
def engine() -> Iterator[Engine]:
    with throwaway_schema("sod_superseded_mig", [], _STUBS) as eng:
        yield eng


def test_the_revision_chains_on_the_previous_head() -> None:
    assert _scripts().get_revision(_REVISION).down_revision == "20261202_tienda_presets_compartidos"


def test_single_head_descends_from_this_revision() -> None:
    scripts = _scripts()
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert _REVISION in {rev.revision for rev in scripts.iterate_revisions(heads[0], "base")}


def test_upgrade_adds_a_nullable_flag_and_keeps_every_row_live(engine) -> None:
    _step(engine, "upgrade")

    assert _columns(engine)["sod_superseded_at"] == ("timestamp without time zone", "YES")
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT sod_id, sod_superseded_at FROM tb_sale_order_detail ORDER BY 1")).all()
    assert [tuple(r) for r in rows] == [(101, None), (111, None)]


def test_the_lock_timeout_is_restored_after_upgrade(engine) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            before = conn.execute(text("SHOW lock_timeout")).scalar()
            _module().upgrade()
            assert conn.execute(text("SHOW lock_timeout")).scalar() == before


def test_downgrade_drops_only_the_flag(engine) -> None:
    before = _columns(engine)
    _step(engine, "upgrade")

    _step(engine, "downgrade")

    assert _columns(engine) == before
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM tb_sale_order_detail")).scalar() == 2
