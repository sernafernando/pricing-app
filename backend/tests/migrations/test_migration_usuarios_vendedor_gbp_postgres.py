"""Migration `20261230_usuarios_vendedor_gbp` (usuario-vendedor S1): `usuarios.sm_id` (nullable, indexed; existing
users keep no vendedor) and the permission `usuarios.vincular_vendedor` for ADMIN; the downgrade restores the previous
schema and removes the permission with its grants. Runs on a throwaway schema with bare stand-ins. Invented data."""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261230_usuarios_vendedor_gbp"
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{_REVISION}.py")
_STUBS = [
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, nombre VARCHAR(255))",
    "INSERT INTO usuarios (nombre) VALUES ('Uno'), ('Dos')",
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('VENTAS')",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre VARCHAR(255), "
    "descripcion TEXT, categoria VARCHAR(50), orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (usuario_id INTEGER, permiso_id INTEGER, concedido BOOLEAN)",
]


def _module():
    spec = importlib.util.spec_from_file_location("usuarios_vendedor_gbp_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_module(), step)()


def _columns(engine: Engine) -> dict[str, tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'usuarios'"
            )
        )
        return {name: (kind, nullable) for name, kind, nullable in rows}


def _grants(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return (
            conn.execute(
                text(
                    "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
                    "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = 'usuarios.vincular_vendedor'"
                )
            )
            .scalars()
            .all()
        )


@pytest.fixture()
def engine() -> Iterator[Engine]:
    with throwaway_schema("usuarios_vendedor_mig", [], _STUBS) as eng:
        yield eng


def test_the_revision_chains_on_ventas_fuera_operaciones_gbp_and_is_an_ancestor_of_the_single_head() -> None:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_revision(_REVISION).down_revision == "20261222_ventas_fuera_operaciones_gbp"
    [head] = scripts.get_heads()  # a later migration may sit on top (#2462); a stale parent would leave two heads
    assert _REVISION in {r.revision for r in scripts.walk_revisions(base="base", head=head)}


def test_upgrade_adds_a_nullable_vendedor_and_grants_the_permission_to_admin(engine: Engine) -> None:
    _step(engine, "upgrade")
    assert _columns(engine)["sm_id"] == ("integer", "YES")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT sm_id FROM usuarios ORDER BY id")).scalars().all() == [None, None]
        assert conn.execute(text("SELECT categoria FROM permisos")).scalars().all() == ["administracion"]
    assert _grants(engine) == ["ADMIN"]


def test_downgrade_restores_the_previous_schema_and_removes_the_permission(engine: Engine) -> None:
    antes = _columns(engine)
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(text("UPDATE usuarios SET sm_id = 5 WHERE nombre = 'Uno'"))
        conn.execute(
            text(
                "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) SELECT 1, id, true FROM permisos"
            )
        )

    _step(engine, "downgrade")

    assert _columns(engine) == antes
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM permisos")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar() == 0
        assert conn.execute(text("SELECT nombre FROM usuarios ORDER BY id")).scalars().all() == ["Uno", "Dos"]
