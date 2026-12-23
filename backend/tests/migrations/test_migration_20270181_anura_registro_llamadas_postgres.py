"""20270181 (anura-registro-llamadas): `clientes.ver_registro_llamadas` for ADMIN and SUPERADMIN only, and the daily
check table as the model declares it. In a throwaway Postgres schema, with bare stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from app.models.anura import AnuraControlDiario
from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270181_anura_registro_llamadas"
CODIGO = "clientes.ver_registro_llamadas"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (id SERIAL PRIMARY KEY, usuario_id INTEGER, permiso_id INTEGER)",
    "INSERT INTO roles (codigo) VALUES ('SUPERADMIN'), ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS')",
    "INSERT INTO permisos (codigo) VALUES ('clientes.ver')",
    "INSERT INTO roles_permisos_base SELECT r.id, p.id FROM roles r, permisos p",
]


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_it_is_in_the_single_chain() -> None:
    script = _script_directory()
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_the_permission_is_for_the_admins_only_and_the_downgrade_leaves_nothing() -> None:
    otorgados = (
        "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
        "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = :c ORDER BY 1"
    )
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert conn.scalars(text(otorgados), {"c": CODIGO}).all() == ["ADMIN", "SUPERADMIN"]
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id) "
                    "SELECT 1, id FROM permisos WHERE codigo = :c"
                ),
                {"c": CODIGO},
            )
        columnas = {c["name"]: c["nullable"] for c in inspect(eng).get_columns("anura_control_diario")}
        assert columnas == {c.name: c.nullable for c in AnuraControlDiario.__table__.columns}
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.scalars(text("SELECT codigo FROM permisos")).all() == ["clientes.ver"]
            assert len(conn.scalars(text(otorgados), {"c": "clientes.ver"}).all()) == 5
            assert conn.scalar(text("SELECT count(*) FROM usuarios_permisos_override")) == 0
        assert not inspect(eng).has_table("anura_control_diario")
