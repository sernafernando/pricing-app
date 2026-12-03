"""Migration `20261220_commercial_transactions_borrado_en_gbp` (odd/tasks/metricas-fuera-borrado-en-gbp.md S3): adds the
nullable `tb_commercial_transactions.borrado_en_gbp_at` flag and the partial index of the flagged documents, keeps every
existing document present (none flagged), and its downgrade drops only those two.

Runs the migration itself on a throwaway schema holding a bare stand-in of the table (its key and a total). The chain
test needs `20261202_metricas_fuera_no_cuadra` (PR #2445) in the tree. Invented data.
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
_REVISION = "20261220_commercial_transactions_borrado_en_gbp"
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{_REVISION}.py")
_STUBS = [
    "CREATE TABLE tb_commercial_transactions (ct_transaction BIGINT PRIMARY KEY, ct_total NUMERIC(18, 2))",
    "INSERT INTO tb_commercial_transactions (ct_transaction, ct_total) VALUES (880001, 10), (880002, 20)",
]


def _module():
    spec = importlib.util.spec_from_file_location("ct_borrado_en_gbp_migration", _PATH)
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
                "WHERE table_schema = current_schema() AND table_name = 'tb_commercial_transactions'"
            )
        )
        return {name: (kind, nullable) for name, kind, nullable in rows}


def _indexes(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND tablename = 'tb_commercial_transactions'"
            )
        )
        return dict(rows.all())


def _scripts() -> ScriptDirectory:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    return ScriptDirectory.from_config(config)


@pytest.fixture()
def engine() -> Iterator[Engine]:
    with throwaway_schema("ct_borrado_mig", [], _STUBS) as eng:
        yield eng


def test_the_revision_chains_on_metricas_fuera_no_cuadra_under_a_single_head() -> None:
    """Its parent is fixed; later migrations may chain on it, so it must be an ancestor of the one head, not the head."""
    scripts = _scripts()
    assert scripts.get_revision(_REVISION).down_revision == "20261202_metricas_fuera_no_cuadra"
    (head,) = scripts.get_heads()
    assert _REVISION in {rev.revision for rev in scripts.iterate_revisions(head, "base")}


def test_upgrade_adds_a_nullable_flag_and_a_partial_index_keeping_every_document_present(engine) -> None:
    _step(engine, "upgrade")

    assert _columns(engine)["borrado_en_gbp_at"] == ("timestamp without time zone", "YES")
    assert "WHERE (borrado_en_gbp_at IS NOT NULL)" in _indexes(engine)["ix_tct_borrado_en_gbp"]
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT ct_transaction, borrado_en_gbp_at FROM tb_commercial_transactions ORDER BY 1"))
        assert [tuple(r) for r in rows] == [(880001, None), (880002, None)]


def test_upgrade_can_be_rerun_after_a_failed_index_build(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX ix_tct_borrado_en_gbp"))

    _step(engine, "upgrade")

    assert "ix_tct_borrado_en_gbp" in _indexes(engine)


def test_downgrade_drops_only_the_flag_and_its_index(engine) -> None:
    before_columns, before_indexes = _columns(engine), _indexes(engine)
    _step(engine, "upgrade")

    _step(engine, "downgrade")

    assert (_columns(engine), _indexes(engine)) == (before_columns, before_indexes)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM tb_commercial_transactions")).scalar() == 2
