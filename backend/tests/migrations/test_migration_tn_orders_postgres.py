"""Migration `20261130_tn_orders` (tn-ventas-directo PR 1): creates the four TN order tables with exactly the columns
the ORM models declare, and the downgrade drops them. Real Postgres, empty schema."""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text

from app.models.tn_order import TnOrder, TnOrderEvent, TnOrderFulfillment, TnOrderItem
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "alembic",
    "versions",
    "20261130_tn_orders.py",
)
_MODELS = (TnOrder, TnOrderItem, TnOrderFulfillment, TnOrderEvent)
# Added later by `20261201_tn_orders_clientes` (its own test covers them).
_LATER = {"cliente_id", "cliente_match_source", "cliente_match_confidence", "cliente_matched_at"}


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("tn_orders_migration", _PATH)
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
    schema = f"tn_ord_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_upgrade_creates_the_model_tables_and_downgrade_drops_them(engine: Engine) -> None:
    _step(engine, "upgrade")

    inspector = inspect(engine)
    for model in _MODELS:
        table = model.__table__
        columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        assert set(columns) == set(table.columns.keys()) - _LATER, table.name
        for column in (c for c in table.columns if c.name not in _LATER):
            assert columns[column.name]["nullable"] == column.nullable, (table.name, column.name)
        assert set(inspector.get_pk_constraint(table.name)["constrained_columns"]) == {
            c.name for c in table.primary_key.columns
        }
        indexed = {tuple(i["column_names"]) for i in inspector.get_indexes(table.name)}
        for column in table.columns:
            if column.index and column.name not in _LATER:
                assert (column.name,) in indexed, (table.name, column.name)

    _step(engine, "downgrade")

    assert not set(inspect(engine).get_table_names()) & {m.__tablename__ for m in _MODELS}
