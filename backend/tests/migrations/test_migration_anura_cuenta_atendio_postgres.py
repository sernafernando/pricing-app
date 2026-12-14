"""Migration `20270133_anura_cuenta_atendio` on a real Postgres: the nullable `anura_llamadas.cuenta_atendio_id` (who
answered an incoming call routed through a group) with its index and `atendio_leido_at` (when the sync read it),
chained after 20270132_crm_conversacion_cierre."""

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

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20270133_anura_cuenta_atendio"


def _module():
    path = os.path.join(_BACKEND, "alembic", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", path)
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
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"anura_atendio_{uuid.uuid4().hex[:8]}"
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


def test_chains_after_the_crm_cierre_and_is_on_the_single_head_line() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20270132_crm_conversacion_cierre")
    script = ScriptDirectory(os.path.join(_BACKEND, "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1
    assert _REVISION in {r.revision for r in script.walk_revisions("base", heads[0])}


@pytest.mark.postgres
def test_upgrade_adds_the_nullable_column_and_index_and_downgrade_drops_them(engine: Engine) -> None:
    with engine.begin() as conn:  # the table as the previous migrations leave it (only what this one touches)
        conn.execute(text("CREATE TABLE anura_llamadas (id BIGSERIAL PRIMARY KEY, cuenta_id BIGINT)"))
        conn.execute(text("INSERT INTO anura_llamadas (cuenta_id) VALUES (9100)"))
    _step(engine, "upgrade")
    insp = inspect(engine)
    (columna,) = [c for c in insp.get_columns("anura_llamadas") if c["name"] == "cuenta_atendio_id"]
    assert columna["nullable"] is True and str(columna["type"]) == "BIGINT"
    assert "ix_anura_llamadas_cuenta_atendio_id" in {i["name"] for i in insp.get_indexes("anura_llamadas")}
    (leido,) = [c for c in insp.get_columns("anura_llamadas") if c["name"] == "atendio_leido_at"]
    assert leido["nullable"] is True and str(leido["type"]) == "TIMESTAMP"
    with engine.connect() as conn:  # existing calls keep their data and start unattributed and unread
        consulta = "SELECT cuenta_id, cuenta_atendio_id, atendio_leido_at FROM anura_llamadas"
        assert conn.execute(text(consulta)).one() == (9100, None, None)

    _step(engine, "downgrade")
    insp = inspect(engine)
    assert not {"cuenta_atendio_id", "atendio_leido_at"} & {c["name"] for c in insp.get_columns("anura_llamadas")}
    assert "ix_anura_llamadas_cuenta_atendio_id" not in {i["name"] for i in insp.get_indexes("anura_llamadas")}
