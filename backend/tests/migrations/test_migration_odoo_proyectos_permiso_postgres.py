"""`20270137_odoo_proyectos_permiso`: the permission `odoo.proyectos` (create Odoo projects, choose who sees them, edit
their stages), seeded for ADMIN only. The downgrade removes it with any later grant. Runs in a throwaway Postgres schema
next to bare stand-ins of the permission tables."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270137_odoo_proyectos_permiso"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (id SERIAL PRIMARY KEY, usuario_id INTEGER, permiso_id INTEGER, "
    "concedido BOOLEAN NOT NULL, otorgado_por_id INTEGER, motivo TEXT, created_at TIMESTAMPTZ, "
    "CONSTRAINT uq_usuario_permiso UNIQUE (usuario_id, permiso_id))",
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('VENTAS')",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.nombre, p.categoria, p.orden, p.es_critico FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY r.codigo"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_anura_revision() -> None:
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == (REVISION, "20270133_anura_cuenta_atendio")


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1  # later revisions may chain after this one


@pytest.mark.postgres
def test_the_permission_is_admin_only_and_the_downgrade_removes_every_grant() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "odoo.proyectos", "Administrar proyectos de Odoo", "odoo", 30, False),
            ]
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT 2, p.id, true FROM permisos p WHERE p.codigo = 'odoo.proyectos'"
                )
            )
        run_migration(eng, "upgrade", _PATH)  # idempotent: ON CONFLICT DO NOTHING
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM permisos")).scalar_one() == 1
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
