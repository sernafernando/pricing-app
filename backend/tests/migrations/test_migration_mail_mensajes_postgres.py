"""Migration `20270135_mail_mensajes` on a real Postgres: messages unique per folder UID, attachments cascade with
their message, `clientes_contactos.fuente` takes 'mail', and the downgrade puts everything back."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, exc, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270135_mail_mensajes"

_DDL = """
CREATE TABLE mail_buzones (id serial PRIMARY KEY);
CREATE TABLE proveedores (id serial PRIMARY KEY);
CREATE TABLE clientes_contactos (
    id serial PRIMARY KEY, fuente varchar(16) NOT NULL,
    CONSTRAINT ck_clientes_contactos_fuente CHECK (fuente IN ('manual', 'whatsapp'))
);
INSERT INTO mail_buzones (id) VALUES (1);
"""

_MENSAJE = (
    "INSERT INTO mail_mensajes (buzon_id, carpeta, uidvalidity, uid, entrante, para, cc) "
    "VALUES (1, 'INBOX', 7, 1, true, '[]', '[]')"
)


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
    schema = f"mail_msg_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == "20270134_mail_buzones"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(text(_MENSAJE))
        conn.execute(text("INSERT INTO mail_adjuntos (mensaje_id, indice) VALUES (1, 0)"))
        conn.execute(text("INSERT INTO mail_sync_estado (buzon_id, carpeta) VALUES (1, 'INBOX')"))
        conn.execute(text("INSERT INTO clientes_contactos (fuente) VALUES ('mail')"))
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(text(_MENSAJE))
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO mail_sync_estado (buzon_id, carpeta) VALUES (1, 'INBOX')"))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM mail_mensajes"))
        assert conn.execute(text("SELECT count(*) FROM mail_adjuntos")).scalar() == 0

    _step(engine, "downgrade")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_mensajes')")).scalar() is None
        assert conn.execute(text("SELECT count(*) FROM clientes_contactos")).scalar() == 0
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO clientes_contactos (fuente) VALUES ('mail')"))
