"""Migration `20270145_mail_borrados` on a real Postgres: the log of deleted mail (mail-acciones-masivas S4) keeps its
rows when the user or the mailbox is deleted, and the downgrade drops it."""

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
_REVISION = "20270145_mail_borrados"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE mail_buzones (id serial PRIMARY KEY);
INSERT INTO usuarios (id) VALUES (1);
INSERT INTO mail_buzones (id) VALUES (1);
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
    schema = f"mail_borr_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == "20270144_preparacion_impresiones"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mail_borrados (usuario_id, buzon_id, buzon_direccion, carpeta, uidvalidity, uid, message_id,"
                " de, para, cc, asunto, fecha, destino) VALUES (1, 1, 'ventas@example.com', 'INBOX', 7, 1,"
                " '<m1@example.org>', 'cliente@example.org', '[]', '[]', 'Hola', now(), 'papelera:INBOX.Trash')"
            )
        )
        assert conn.execute(text("SELECT borrado_at IS NOT NULL FROM mail_borrados")).scalar() is True
        # A row is pending while the server acts, confirmed after (a row written without it is a confirmed one).
        assert conn.execute(text("SELECT estado FROM mail_borrados")).scalar() == "confirmado"
        conn.execute(text("DELETE FROM usuarios"))
        conn.execute(text("DELETE FROM mail_buzones"))
        fila = conn.execute(text("SELECT usuario_id, buzon_id, buzon_direccion FROM mail_borrados")).one()
        assert tuple(fila) == (None, None, "ventas@example.com")  # the log outlives who and where
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_borrados')")).scalar() is None
