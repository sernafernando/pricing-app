"""Migration `20270187_mail_templates` on a real Postgres: the two tables, one user or role per assignment and once each,
the sharing permission granted only to ADMIN, and a clean downgrade."""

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
from tests.migrations.test_migration_mail_buzones_postgres import _DDL, _VERSIONS

_REVISION = "20270187_mail_templates"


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
    schema = f"mail_tpl_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(_DDL)
            conn.execute(text("INSERT INTO roles (id, codigo) VALUES (2, 'ADMIN'), (3, 'SUPERADMIN')"))
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT codigo, categoria FROM permisos")).all() == [("mail.share_templates", "mail")]
        granted = "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id"
        assert conn.execute(text(granted)).scalars().all() == ["ADMIN"]
        conn.execute(text("INSERT INTO mail_templates (name, subject, body, created_by) VALUES ('A', '', 'Hola', 1)"))
        conn.execute(text("INSERT INTO mail_template_assignments (template_id, user_id) VALUES (1, 1)"))
        conn.execute(text("INSERT INTO mail_template_assignments (template_id, role_id) VALUES (1, 1)"))
    for row in ("(1, 1, 1)", "(1, NULL, NULL)", "(1, 1, NULL)", "(1, NULL, 1)"):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(f"INSERT INTO mail_template_assignments (template_id, user_id, role_id) VALUES {row}"))
    with engine.begin() as conn:
        # What was shared outlives its creator; its assignments go with it.
        conn.execute(text("DELETE FROM usuarios WHERE id = 1"))
        assert conn.execute(text("SELECT created_by FROM mail_templates")).all() == [(None,)]
        assert conn.execute(text("SELECT count(*) FROM mail_template_assignments")).scalar() == 1
        conn.execute(text("DELETE FROM mail_templates"))
        assert conn.execute(text("SELECT count(*) FROM mail_template_assignments")).scalar() == 0

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_templates')")).scalar() is None
        assert conn.execute(text("SELECT to_regclass('mail_template_assignments')")).scalar() is None
        assert conn.execute(text("SELECT count(*) FROM permisos")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar() == 0
