"""Migration `20270183_mail_conversaciones` on a real Postgres: an empty column and the preferences table;
the mail already there is not touched, and the downgrade takes everything out."""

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
_REVISION = "20270183_mail_conversaciones"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
INSERT INTO usuarios DEFAULT VALUES;
CREATE TABLE mail_mensajes (id bigserial PRIMARY KEY, buzon_id int, carpeta varchar(255), message_id varchar(255),
    in_reply_to varchar(255), referencias text, hilo_id varchar(255), fecha timestamptz);
INSERT INTO mail_mensajes (buzon_id, message_id, referencias, hilo_id) VALUES (1, '<b@x>', '<r@x><a@x>', '<r@x>');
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
    schema = f"mail_conv_mig_{uuid.uuid4().hex[:8]}"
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


def test_it_is_in_the_chain_of_the_single_head() -> None:
    script = _script_directory()
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT conversacion, hilo_id FROM mail_mensajes")).all() == [(None, "<r@x>")]
        conn.execute(text("INSERT INTO mail_preferencias (usuario_id) VALUES (1)"))
        assert conn.execute(text("SELECT agrupar FROM mail_preferencias")).scalar_one() is False
        conn.execute(text("DELETE FROM usuarios"))
        assert conn.execute(text("SELECT count(*) FROM mail_preferencias")).scalar_one() == 0
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_preferencias')")).scalar_one() is None
        assert "conversacion" not in conn.execute(text("SELECT * FROM mail_mensajes")).keys()
