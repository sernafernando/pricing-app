"""`20270113_whatsapp_carpetas` (WhatsApp folders and flags PR 1): one folder per chat per user, names unique ignoring
case (per user; globals among themselves), the palette enforced, the four default global flags, and
`whatsapp.etiquetas_globales` for ADMIN only. The downgrade removes all of it, grants added later included. Runs in a
throwaway Postgres schema next to bare stand-ins of the tables it touches."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270113_whatsapp_carpetas"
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
    "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY)",
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS')",
    "INSERT INTO usuarios (username) VALUES ('ana'), ('beto')",
    "INSERT INTO whatsapp_chats DEFAULT VALUES",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id"
)
_TABLAS = ("whatsapp_carpetas", "whatsapp_chat_carpeta", "whatsapp_etiquetas", "whatsapp_chat_etiquetas")


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def _rechaza(eng, sql: str) -> None:
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(text(sql))


def test_chains_after_whatsapp_derivaciones_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    # Assigned by the orchestrator: ... 0111 CRM 2a -> 0112 W4 -> 0113 this.
    assert script.get_revision(REVISION).down_revision == "20270112_whatsapp_derivaciones"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_folders_flags_defaults_and_the_permission_then_all_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "whatsapp.etiquetas_globales", "whatsapp")
            ]
            defaults = conn.execute(
                text("SELECT nombre, color FROM whatsapp_etiquetas WHERE usuario_id IS NULL ORDER BY nombre")
            )
            assert [tuple(r) for r in defaults] == [
                ("Para cotizar", "amarillo"),
                ("Postventa", "violeta"),
                ("Seguimiento", "azul"),
                ("Urgente", "rojo"),
            ]
            conn.execute(text("INSERT INTO whatsapp_carpetas (usuario_id, nombre) VALUES (1, 'Obras'), (2, 'Obras')"))
            conn.execute(text("INSERT INTO whatsapp_carpetas (usuario_id, nombre) VALUES (1, 'Otra')"))
            conn.execute(
                text("INSERT INTO whatsapp_chat_carpeta (usuario_id, chat_id, carpeta_id) VALUES (1, 1, 1), (2, 1, 2)")
            )
            conn.execute(
                text("INSERT INTO whatsapp_etiquetas (usuario_id, nombre, color) VALUES (1, 'Urgente', 'gris')")
            )
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT 2, id, true FROM permisos"
                )
            )
        _rechaza(eng, "INSERT INTO whatsapp_carpetas (usuario_id, nombre) VALUES (1, 'OBRAS')")
        _rechaza(eng, "INSERT INTO whatsapp_chat_carpeta (usuario_id, chat_id, carpeta_id) VALUES (1, 1, 3)")
        _rechaza(eng, "INSERT INTO whatsapp_etiquetas (nombre, color) VALUES ('urgente', 'azul')")
        _rechaza(eng, "INSERT INTO whatsapp_etiquetas (usuario_id, nombre, color) VALUES (1, 'urgente', 'azul')")
        _rechaza(eng, "INSERT INTO whatsapp_etiquetas (usuario_id, nombre, color) VALUES (1, 'Nueva', 'fucsia')")
        with eng.begin() as conn:
            # Deleting a folder sends its chats back to the inbox.
            conn.execute(text("DELETE FROM whatsapp_carpetas WHERE id = 1"))
            assert conn.execute(text("SELECT count(*) FROM whatsapp_chat_carpeta")).scalar_one() == 1
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
            existentes = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() "
                    "AND table_name = ANY(:tablas)"
                ),
                {"tablas": list(_TABLAS)},
            ).scalar_one()
            assert existentes == 0
            assert conn.execute(text("SELECT count(*) FROM whatsapp_chats")).scalar_one() == 1
