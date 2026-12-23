"""`20270110_odoo_usuarios` (Odoo P1): the `odoo_credenciales` table (each user's Odoo key, encrypted; no plaintext
column) and the permissions `odoo.calendario_tareas` and `usuarios.gestionar_odoo`, seeded for ADMIN only. The
downgrade removes the table and both permissions with any later grant. Runs in a throwaway Postgres schema next to bare
stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270110_odoo_usuarios"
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
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS')",
    "INSERT INTO usuarios (username) VALUES ('ana'), ('beto')",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria, p.es_critico FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY p.codigo"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_whatsapp_familiares_revision() -> None:
    """Assigned by the orchestrator: after 20270115_whatsapp_familiares, which lands right after #2555."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == (REVISION, "20270115_whatsapp_familiares")


@pytest.mark.postgres
def test_the_table_holds_no_plaintext_and_the_permissions_are_admin_only() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            columnas = {
                r[0]: r[1]
                for r in conn.execute(
                    text(
                        "SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_name = 'odoo_credenciales' AND table_schema = current_schema()"
                    )
                )
            }
            assert columnas == {
                "usuario_id": "integer",
                "odoo_user_id": "integer",
                "odoo_partner_id": "integer",
                "key_cifrada": "bytea",
                "emitida_el": "timestamp with time zone",
                "vence_el": "timestamp with time zone",
                "revocada_el": "timestamp with time zone",
                "version_cifrado": "smallint",
            }
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "odoo.calendario_tareas", "odoo", False),
                ("ADMIN", "odoo.ver_equipo", "odoo", False),
                ("ADMIN", "usuarios.gestionar_odoo", "administracion", True),
            ]
            # the sync queue: no FK to usuarios (a deleted user's twin must still be disabled)
            conn.execute(text("INSERT INTO odoo_sync_pendientes (usuario_id) VALUES (999)"))
            fila = conn.execute(text("SELECT intentos, proximo_intento_el IS NOT NULL FROM odoo_sync_pendientes")).one()
            assert tuple(fila) == (0, True)
            conn.execute(text("INSERT INTO odoo_credenciales (usuario_id, odoo_user_id) VALUES (1, 41)"))
            with pytest.raises(Exception):  # one Odoo twin per Pricing user
                with conn.begin_nested():
                    conn.execute(text("INSERT INTO odoo_credenciales (usuario_id, odoo_user_id) VALUES (2, 41)"))
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT 2, p.id, true FROM permisos p WHERE p.codigo = 'odoo.calendario_tareas'"
                )
            )
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
            for table in ("odoo_credenciales", "odoo_sync_pendientes"):
                assert conn.execute(text(f"SELECT to_regclass('{table}')")).scalar_one() is None, table
