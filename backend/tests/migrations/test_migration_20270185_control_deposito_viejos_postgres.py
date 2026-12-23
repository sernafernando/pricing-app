"""Migration `20270185_control_deposito_viejos` on a real Postgres: every item still pending is marked as old, nothing
else about it changes, and the downgrade takes only the mark away."""

from __future__ import annotations

import os
import uuid
from typing import Iterator

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.migrations.test_migration_anura_renovacion_postgres import _BACKEND

_REVISION = "20270185_control_deposito_viejos"
_ROWS = "SELECT id, estado, serial_number, created_at, updated_at FROM rma_control_deposito_items ORDER BY id"


def _step(engine: Engine, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    script = ScriptDirectory(os.path.join(_BACKEND, "alembic"))
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(script.get_revision(_REVISION).module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"depo_viejos_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE rma_control_deposito_items (id SERIAL PRIMARY KEY, serial_number VARCHAR(100), "
                "estado VARCHAR(20) NOT NULL DEFAULT 'pendiente', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                "updated_at TIMESTAMPTZ)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO rma_control_deposito_items (serial_number, estado) "
                "VALUES ('A', 'pendiente'), ('B', 'rma'), ('C', 'deposito'), ('D', 'no_baja'), (NULL, 'pendiente')"
            )
        )
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_it_is_on_the_single_head_line() -> None:
    script = ScriptDirectory(os.path.join(_BACKEND, "alembic"))
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions("base", head)}


@pytest.mark.postgres
def test_marks_the_pending_ones_and_changes_nothing_else(engine: Engine) -> None:
    with engine.connect() as conn:
        before = conn.execute(text(_ROWS)).all()

    _step(engine, "upgrade")

    with engine.begin() as conn:
        assert conn.execute(text(_ROWS)).all() == before
        marked = conn.execute(text("SELECT id FROM rma_control_deposito_items WHERE marcado_viejo ORDER BY id"))
        assert marked.scalars().all() == [1, 5]
        # The API of the previous version keeps inserting without the column until it is restarted.
        new = conn.execute(
            text("INSERT INTO rma_control_deposito_items (serial_number) VALUES ('E') RETURNING marcado_viejo")
        )
        assert new.scalar_one() is False

    _step(engine, "downgrade")

    with engine.connect() as conn:
        assert conn.execute(text(_ROWS)).all()[:5] == before
        assert "marcado_viejo" not in conn.execute(text("SELECT * FROM rma_control_deposito_items")).keys()
