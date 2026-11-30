"""Migration `20261201_tn_orders_clientes` (tn-ventas-directo L60b): adds the customer link columns to `tn_orders`
and creates `cliente_datos_tn`, matching the ORM models; downgrade removes both. Real Postgres, empty schema."""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text

from app.models.cliente_dato_tn import ClienteDatoTn
from app.models.tn_order import TnOrder
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_LINK = ("cliente_id", "cliente_match_source", "cliente_match_confidence", "cliente_matched_at")


def _step(engine: Engine, filename: str, step: str) -> None:
    spec = importlib.util.spec_from_file_location(filename, os.path.join(_VERSIONS, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"tn_cli_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        _step(engine, "20261130_tn_orders.py", "upgrade")
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_upgrade_matches_the_models_and_downgrade_reverts(engine: Engine) -> None:
    _step(engine, "20261201_tn_orders_clientes.py", "upgrade")

    inspector = inspect(engine)
    assert {c["name"] for c in inspector.get_columns("tn_orders")} == set(TnOrder.__table__.columns.keys())
    columns = {c["name"]: c for c in inspector.get_columns("cliente_datos_tn")}
    assert set(columns) == set(ClienteDatoTn.__table__.columns.keys())
    for column in ClienteDatoTn.__table__.columns:
        assert columns[column.name]["nullable"] == column.nullable, column.name
    uniques = {tuple(u["column_names"]) for u in inspector.get_unique_constraints("cliente_datos_tn")}
    assert ("cust_id", "campo", "valor") in uniques

    _step(engine, "20261201_tn_orders_clientes.py", "downgrade")

    inspector = inspect(engine)
    assert "cliente_datos_tn" not in inspector.get_table_names()
    assert not set(_LINK) & {c["name"] for c in inspector.get_columns("tn_orders")}
