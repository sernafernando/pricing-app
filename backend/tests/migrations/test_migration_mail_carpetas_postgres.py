"""Migration `20270148_mail_carpetas` on a real Postgres: every folder's state row gets what LIST says of it (an
existing row stays on the server) and a mail gets its `huella`; the downgrade takes them out."""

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
_REVISION = "20270148_mail_carpetas"

_DDL = """
CREATE TABLE mail_sync_estado (id serial PRIMARY KEY, buzon_id integer NOT NULL, carpeta varchar(255) NOT NULL);
CREATE TABLE mail_mensajes (id bigserial PRIMARY KEY, buzon_id integer NOT NULL, carpeta varchar(255) NOT NULL);
INSERT INTO mail_sync_estado (buzon_id, carpeta) VALUES (1, 'INBOX');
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
    schema = f"mail_carp_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == "20270147_gbp_ws_vendedores"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


def _columnas(conn, tabla: str) -> set[str]:
    return set(
        conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :t"
            ),
            {"t": tabla},
        ).scalars()
    )


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        fila = conn.execute(text("SELECT en_servidor, delimitador, atributos FROM mail_sync_estado")).one()
        assert tuple(fila) == (True, None, None)  # INBOX, already read, is still on the server
        conn.execute(
            text(
                "INSERT INTO mail_mensajes (buzon_id, carpeta, huella, movido_desde)"
                " VALUES (1, 'INBOX', repeat('a', 64), '{\"carpeta\": \"INBOX.spam\"}')"
            )
        )
        indices = conn.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")).scalars()
        assert "ix_mail_mensajes_buzon_huella" in set(indices)
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert not {"en_servidor", "delimitador", "atributos"} & _columnas(conn, "mail_sync_estado")
        assert not {"huella", "movido_desde", "movido_at"} & _columnas(conn, "mail_mensajes")
