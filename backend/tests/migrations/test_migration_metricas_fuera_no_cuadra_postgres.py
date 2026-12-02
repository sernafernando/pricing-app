"""Migration `20261202_metricas_fuera_no_cuadra` (live-GBP study §8.3, slice 1): the post-write guard's flag on
`ventas_fuera_ml_metricas`, nullable, so existing rows stay as they are; upgrade/downgrade on a real Postgres."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261202_metricas_fuera_no_cuadra"
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{_REVISION}.py")


def _script_directory() -> ScriptDirectory:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    return ScriptDirectory.from_config(config)


def _module():
    spec = importlib.util.spec_from_file_location("metricas_fuera_no_cuadra_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestMigrationGraph:
    def test_single_head_descends_from_this_revision(self) -> None:
        scripts = _script_directory()
        heads = scripts.get_heads()
        assert len(heads) == 1
        lineage = {rev.revision for rev in scripts.iterate_revisions(heads[0], "base")}
        assert _REVISION in lineage

    def test_chains_on_the_previous_head(self) -> None:
        assert _script_directory().get_revision(_REVISION).down_revision == "20261209_sale_order_header_borrado_en_gbp"


@pytest.fixture()
def pg_engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"vf_no_cuadra_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE ventas_fuera_ml_metricas (id SERIAL PRIMARY KEY, it_transaction BIGINT NOT NULL,"
                    " ct_transaction BIGINT, monto_total NUMERIC(18, 2) NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO ventas_fuera_ml_metricas (it_transaction, ct_transaction, monto_total) VALUES (1, 9, 5)"
                )
            )
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _run(engine: Engine, fn: str) -> None:
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            getattr(_module(), fn)()


@pytest.mark.postgres
def test_upgrade_adds_a_nullable_flag_that_leaves_rows_unflagged_and_downgrade_drops_it(pg_engine: Engine) -> None:
    _run(pg_engine, "upgrade")

    with pg_engine.begin() as conn:
        columnas = {c["name"]: c for c in inspect(conn).get_columns("ventas_fuera_ml_metricas")}
        assert columnas["agregado_no_cuadra_at"]["nullable"] is True
        assert "TIMESTAMP" in str(columnas["agregado_no_cuadra_at"]["type"]).upper()
        assert conn.execute(
            text("SELECT it_transaction, monto_total, agregado_no_cuadra_at FROM ventas_fuera_ml_metricas")
        ).all() == [(1, 5, None)]

    _run(pg_engine, "downgrade")

    with pg_engine.begin() as conn:
        assert "agregado_no_cuadra_at" not in {c["name"] for c in inspect(conn).get_columns("ventas_fuera_ml_metricas")}
        assert conn.execute(text("SELECT count(*) FROM ventas_fuera_ml_metricas")).scalar() == 1
