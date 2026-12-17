"""Migration `20270156_mail_firmas` on a real Postgres: one signature per user or per mailbox (never both, never
two), and a draft remembers its signature; the downgrade takes them out."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270156_mail_firmas"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE mail_buzones (id serial PRIMARY KEY);
CREATE TABLE mail_borradores (id serial PRIMARY KEY);
INSERT INTO usuarios DEFAULT VALUES;
INSERT INTO mail_buzones DEFAULT VALUES;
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
    schema = f"mail_firmas_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == "20270155_tn_push_pendiente"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


_INSERT = "INSERT INTO mail_firmas (usuario_id, buzon_id, contenido) VALUES (:u, :b, '<p>x</p>')"


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(text(_INSERT), {"u": 1, "b": None})
        conn.execute(text(_INSERT), {"u": None, "b": 1})
        conn.execute(
            text("""INSERT INTO mail_borradores (firma) VALUES ('{"logo_url": null, "contenido": "<p>x</p>"}')""")
        )
    for u, b in ((1, None), (None, 1), (1, 1), (None, None)):  # a second one of each, both, neither
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(_INSERT), {"u": u, "b": b})
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_firmas')")).scalar() is None
        columnas = conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = current_schema() AND table_name = 'mail_borradores'"
            )
        ).scalars()
        assert "firma" not in set(columnas)
