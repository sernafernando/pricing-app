"""Migration `20270182_anura_renovacion` on a real Postgres: `anura_renovacion` (the limits of the offline token
request) and `anura_credencial.sesion_desde`; the stored credential is untouched."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text

from app.models.anura import AnuraCredencial, AnuraRenovacion
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20270182_anura_renovacion"


def _step(engine: Engine, step: str) -> None:
    path = os.path.join(_BACKEND, "alembic", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", path)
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
    schema = f"anura_renov_{uuid.uuid4().hex[:8]}"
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


def test_it_is_on_the_single_head_line() -> None:
    script = ScriptDirectory(os.path.join(_BACKEND, "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1
    assert _REVISION in {r.revision for r in script.walk_revisions("base", heads[0])}


@pytest.mark.postgres
def test_upgrade_matches_the_models_and_keeps_the_stored_token(engine: Engine) -> None:
    with engine.begin() as conn:  # the table as 20261212_anura_llamadas leaves it
        conn.execute(
            text(
                "CREATE TABLE anura_credencial (id INTEGER PRIMARY KEY CHECK (id = 1), refresh_token TEXT NOT NULL, "
                "origen_env VARCHAR(64) NOT NULL, actualizado_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        )
        conn.execute(text("INSERT INTO anura_credencial (id, refresh_token, origen_env) VALUES (1, 'x', 'y')"))
    _step(engine, "upgrade")
    for model in (AnuraCredencial, AnuraRenovacion):
        columnas = {c["name"]: c["nullable"] for c in inspect(engine).get_columns(model.__tablename__)}
        assert columnas == {c.name: c.nullable for c in model.__table__.columns}
    with engine.connect() as conn:
        fila = conn.execute(text("SELECT refresh_token, origen_env, sesion_desde FROM anura_credencial")).one()
        assert fila == ("x", "y", None)
    with pytest.raises(Exception), engine.begin() as conn:  # one row only: one set of limits
        conn.execute(text("INSERT INTO anura_renovacion (id, origen_env) VALUES (2, 'y')"))

    _step(engine, "downgrade")
    assert "anura_renovacion" not in inspect(engine).get_table_names()
    assert "sesion_desde" not in {c["name"] for c in inspect(engine).get_columns("anura_credencial")}
