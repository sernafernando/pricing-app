"""Migration `20270222_cancelled_parcel_marks` on a real Postgres: the same table the model describes, and back."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Iterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Column, Engine, Integer, MetaData, Table, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.models.cancelled_parcel_mark import CancelledParcelMark
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_REVISION = "20270222_cancelled_parcel_marks"
_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "alembic" / "versions").is_dir())
TABLE = CancelledParcelMark.__tablename__


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig_marks", _ROOT / "alembic" / "versions" / f"{_REVISION}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"parcel_marks_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE usuarios (id serial PRIMARY KEY); INSERT INTO usuarios DEFAULT VALUES")
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_it_is_in_the_chain() -> None:
    script = _script_directory()
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_up_and_down(engine) -> None:
    _step(engine, "upgrade")

    metadata = MetaData()
    Table("usuarios", metadata, Column("id", Integer, primary_key=True))
    model = CancelledParcelMark.__table__.to_metadata(metadata)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"include_object": lambda obj, name, kind, *_: kind != "table" or name == TABLE}
        )
        assert compare_metadata(ctx, metadata) == []
        checks = {c["name"] for c in inspect(conn).get_check_constraints(TABLE)}
        assert checks == {c.name for c in model.constraints if (c.name or "").startswith("ck_")}

    _step(engine, "downgrade")
    assert not inspect(engine).has_table(TABLE)


@pytest.mark.postgres
def test_what_the_database_refuses(engine) -> None:
    _step(engine, "upgrade")

    def insert(columns: str, values: str) -> None:
        with engine.begin() as conn:
            conn.execute(text(f"INSERT INTO {TABLE} ({columns}) VALUES ({values})"))

    insert("shipping_id, kind, user_id", "'1', 'lost', 1")
    insert("shipping_id, kind, user_id, undone_at", "'1', 'lost', 1, now()")
    insert("shipping_id, kind, source", "'1', 'invoiced', 'odoo'")
    insert("shipping_id, kind, user_id", "'1', 'unit', 1")
    insert("shipping_id, kind, user_id", "'1', 'unit', 1")
    insert("kind, user_id", "'loose', 1")
    for columns, values in [
        ("shipping_id, kind, user_id", "'1', 'lost', 1"),  # twice
        ("shipping_id, kind, user_id", "'1', 'found', 1"),
        ("shipping_id, kind, user_id", "'1', 'loose', 1"),
        ("kind, user_id", "'lost', 1"),
        ("shipping_id, kind", "'1', 'covered'"),  # nobody did it
        ("shipping_id, kind, user_id, method", "'1', 'returned', 1, 'phone'"),
        ("shipping_id, kind, user_id, condition", "'1', 'returned', 1, 'wet'"),
    ]:
        with pytest.raises(IntegrityError):
            insert(columns, values)
