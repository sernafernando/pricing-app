"""Migration `20270134_mail_buzones` on a real Postgres: the two tables with their one-of check and uniqueness, the
three mail permissions with no role grant, and a clean downgrade."""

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
_REVISION = "20270134_mail_buzones"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE roles (id serial PRIMARY KEY, codigo varchar(50) UNIQUE);
CREATE TABLE permisos (
    id serial PRIMARY KEY, codigo varchar(100) UNIQUE NOT NULL, nombre varchar(200), descripcion text,
    categoria varchar(50), orden int, es_critico boolean, created_at timestamptz
);
CREATE TABLE roles_permisos_base (
    id serial PRIMARY KEY, rol_id int REFERENCES roles(id), permiso_id int REFERENCES permisos(id),
    UNIQUE (rol_id, permiso_id)
);
CREATE TABLE usuarios_permisos_override (
    id serial PRIMARY KEY, usuario_id int REFERENCES usuarios(id), permiso_id int REFERENCES permisos(id),
    concedido boolean NOT NULL
);
INSERT INTO usuarios (id) VALUES (1);
INSERT INTO roles (id, codigo) VALUES (1, 'VENTAS');
"""

_BUZON = """
INSERT INTO mail_buzones (direccion, nombre, imap_host, imap_puerto, smtp_host, smtp_puerto, usuario, password_cifrada)
VALUES ('ventas@example.com', 'Ventas', 'imap.example.com', 993, 'smtp.example.com', 465, 'ventas', 'x')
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
    schema = f"mail_buz_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == "20270132_crm_conversacion_cierre"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_creates_the_tables_and_the_permissions_without_grants(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        codigos = conn.execute(text("SELECT codigo FROM permisos WHERE categoria = 'mail' ORDER BY orden")).scalars()
        assert list(codigos) == ["mail.administrar", "mail.ver", "mail.escribir"]
        assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar() == 0
        conn.execute(text(_BUZON))
        conn.execute(text("INSERT INTO mail_buzon_asignaciones (buzon_id, usuario_id) VALUES (1, 1)"))
        conn.execute(text("INSERT INTO mail_buzon_asignaciones (buzon_id, rol_id) VALUES (1, 1)"))
    for fila in ("(1, 1, 1)", "(1, NULL, NULL)"):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(f"INSERT INTO mail_buzon_asignaciones (buzon_id, usuario_id, rol_id) VALUES {fila}"))
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO mail_buzon_asignaciones (buzon_id, usuario_id) VALUES (1, 1)"))
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(text(_BUZON))

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_buzones')")).scalar() is None
        assert conn.execute(text("SELECT count(*) FROM permisos WHERE categoria = 'mail'")).scalar() == 0
