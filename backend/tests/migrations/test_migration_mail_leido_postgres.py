"""Migration `20270143_mail_leido` on a real Postgres: received mail stored so far starts unread (the next sync reads
its \\Seen), sent mail is read, new rows default to unread and not pending, and the downgrade drops both columns."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270143_mail_leido"

_DDL = """
CREATE TABLE mail_mensajes (id bigserial PRIMARY KEY, buzon_id integer, entrante boolean NOT NULL);
INSERT INTO mail_mensajes (id, entrante) VALUES (1, true), (2, false);
"""


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", os.path.join(_VERSIONS, f"{_REVISION}.py"))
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
    schema = f"mail_leido_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(_DDL)
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270142_clientes_crear_permiso"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        filas = conn.execute(text("SELECT id, leido, leido_pendiente FROM mail_mensajes ORDER BY id")).all()
        assert [tuple(f) for f in filas] == [(1, False, False), (2, True, False)]
        conn.execute(text("INSERT INTO mail_mensajes (id, entrante) VALUES (3, true)"))
        assert conn.execute(text("SELECT leido FROM mail_mensajes WHERE id = 3")).scalar() is False
        # `no_leidos` counts on every reload: a partial index over the unread received mail only.
        indice = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_mail_mensajes_no_leidos'")
        ).scalar()
        assert indice is not None and "(buzon_id)" in indice
        assert "entrante" in indice and "NOT leido" in indice
    _step(engine, "downgrade")
    with engine.connect() as conn:
        columnas = conn.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = 'mail_mensajes'")
        ).scalars()
        assert {"leido", "leido_pendiente"}.isdisjoint(set(columnas))
