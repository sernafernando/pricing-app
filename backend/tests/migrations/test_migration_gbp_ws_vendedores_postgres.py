"""Migration `20270147_gbp_ws_vendedores` on a real Postgres: the per-seller GBP web-service users (one per seller,
one seller per WS user), the `gbp.ws_vendedores` permission granted to ADMIN only, and a clean downgrade."""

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
_REVISION = "20270147_gbp_ws_vendedores"
_DOWN = "20270145_mail_borrados"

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
INSERT INTO roles (id, codigo) VALUES (1, 'ADMIN'), (2, 'VENTAS'), (3, 'SUPERADMIN');
"""


def _fila(sm_id: int, usuario: str) -> str:
    return (
        "INSERT INTO gbp_ws_vendedores (sm_id, usuario, password_cifrada, creado_por) "
        f"VALUES ({sm_id}, '{usuario}', 'cifrada', 1)"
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
    schema = f"gbp_ws_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == _DOWN
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_creates_the_table_and_the_admin_only_permission(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        permiso = conn.execute(
            text("SELECT categoria, es_critico FROM permisos WHERE codigo = 'gbp.ws_vendedores'")
        ).one()
        assert tuple(permiso) == ("configuracion", True)
        roles = conn.execute(
            text(
                "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
                "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = 'gbp.ws_vendedores'"
            )
        ).scalars()
        assert list(roles) == ["ADMIN"]
        conn.execute(text(_fila(7, "ws.v7")))
        activo = conn.execute(text("SELECT activo FROM gbp_ws_vendedores WHERE sm_id = 7")).scalar()
        assert activo is True
    for duplicada in (_fila(7, "ws.otro"), _fila(8, "ws.v7")):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(duplicada))

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('gbp_ws_vendedores')")).scalar() is None
        assert conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = 'gbp.ws_vendedores'")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar() == 0
