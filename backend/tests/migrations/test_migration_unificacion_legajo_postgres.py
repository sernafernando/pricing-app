"""`20270109_unificacion_legajo` (CRM D4 PR 1a): the legajo's Anura extension column, one legajo per extension, and
the permission `rrhh.unificar` seeded for ADMIN only; the downgrade removes all of it, grants added later included.
Runs in a throwaway Postgres schema next to bare stand-ins of the tables it touches."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270109_unificacion_legajo"
CODIGO = "rrhh.unificar"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, username VARCHAR(100) UNIQUE)",
    "CREATE TABLE usuarios_permisos_override (id SERIAL PRIMARY KEY, usuario_id INTEGER, permiso_id INTEGER, "
    "concedido BOOLEAN NOT NULL, otorgado_por_id INTEGER, motivo TEXT, created_at TIMESTAMPTZ, "
    "CONSTRAINT uq_usuario_permiso UNIQUE (usuario_id, permiso_id))",
    "CREATE TABLE rrhh_empleados (id SERIAL PRIMARY KEY, legajo VARCHAR(20) UNIQUE NOT NULL)",
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS')",
    "INSERT INTO usuarios (username) VALUES ('dmendoza')",
    "INSERT INTO rrhh_empleados (legajo) VALUES ('7'), ('8'), ('9')",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria, p.es_critico FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id"
)
_COLUMN = (
    "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'rrhh_empleados' AND column_name = 'anura_cuenta_id'"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_whatsapp_envios_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    # Assigned by the orchestrator: WhatsApp sending (W1) first, owner's priority.
    assert script.get_revision(REVISION).down_revision == "20270108_whatsapp_envios"
    [head] = script.get_heads()  # a later migration may sit on top; a stale parent would leave two heads
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_one_legajo_per_extension_the_permission_for_admin_only_and_all_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [("ADMIN", CODIGO, "rrhh", False)]
            # Existing legajos keep no extension; several may have none.
            assert (
                conn.execute(text("SELECT count(*) FROM rrhh_empleados WHERE anura_cuenta_id IS NULL")).scalar_one()
                == 3
            )
            conn.execute(text("UPDATE rrhh_empleados SET anura_cuenta_id = 501 WHERE legajo = '7'"))
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT u.id, p.id, true FROM usuarios u, permisos p"
                )
            )
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text("UPDATE rrhh_empleados SET anura_cuenta_id = 501 WHERE legajo = '8'"))
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
            assert conn.execute(text(_COLUMN)).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM rrhh_empleados")).scalar_one() == 3
