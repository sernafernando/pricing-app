"""MCP first Clásica load (GO (2)): `mcp_write_plans` gains the approval columns (existing plans need none) and the
permission `mcp.aprobar_primera_clasica` is granted to the ADMIN role only (owner 22/12: "daselo al rol admin";
SUPERADMIN implicit). The downgrade removes both, with every grant. Throwaway Postgres schema with bare stand-ins of the tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270171_mcp_primera_clasica_aprobacion"
CODIGO = "mcp.aprobar_primera_clasica"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, username VARCHAR(100) UNIQUE)",
    "CREATE TABLE usuarios_permisos_override (id SERIAL PRIMARY KEY, usuario_id INTEGER, permiso_id INTEGER, "
    "concedido BOOLEAN NOT NULL)",
    "CREATE TABLE mcp_write_plans (id SERIAL PRIMARY KEY, plan_id VARCHAR(40) UNIQUE NOT NULL)",
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING')",
    "INSERT INTO mcp_write_plans (plan_id) VALUES ('p_viejo')",
]
_ROLES = (
    "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
    "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = :codigo ORDER BY r.codigo"
)
_COLUMNS = (
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'mcp_write_plans' ORDER BY column_name"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_main_head_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270168_clasica_unchanged_days"  # main head at push
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_adds_approval_columns_and_the_permission_for_admin_and_downgrade_removes_them() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            columns = [r[0] for r in conn.execute(text(_COLUMNS))]
            assert {"requiere_aprobacion", "aprobado_por_id", "aprobado_at"} <= set(columns)
            viejo = conn.execute(
                text("SELECT requiere_aprobacion, aprobado_por_id, aprobado_at FROM mcp_write_plans")
            ).one()
            assert tuple(viejo) == (False, None, None)  # plans made before need no approval
            fila = conn.execute(
                text("SELECT categoria, es_critico FROM permisos WHERE codigo = :c"), {"c": CODIGO}
            ).one()
            assert tuple(fila) == ("administracion", True)
            assert [r[0] for r in conn.execute(text(_ROLES), {"codigo": CODIGO})] == ["ADMIN"]
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert [r[0] for r in conn.execute(text(_COLUMNS))] == ["id", "plan_id"]
            assert conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = :c"), {"c": CODIGO}).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar() == 0
