"""`ventas.editar_costo` (manual sale cost edits of ventas por fuera and Tienda Nube) is seeded for ADMIN, plus a
user-level grant for dmendoza and nacho (owner decision), and removed on downgrade (overrides included). Runs in a throwaway Postgres schema next to bare stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20261221_ventas_editar_costo_permiso"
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
]
_USERS = "INSERT INTO usuarios (username) VALUES ('otro'), ('dmendoza'), ('nacho')"
_OVERRIDES = (
    "SELECT u.username, o.concedido FROM usuarios_permisos_override o JOIN usuarios u ON u.id = o.usuario_id "
    "JOIN permisos p ON p.id = o.permiso_id WHERE p.codigo = 'ventas.editar_costo' ORDER BY u.username"
)
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
    "JOIN permisos p ON p.id = rp.permiso_id"
)


def _stubs(eng, *extra: str) -> None:
    with eng.begin() as conn:
        for statement in (*_STUBS, *extra):
            conn.execute(text(statement))


def _build(eng) -> None:
    _stubs(eng, _USERS)
    run_migration(eng, "upgrade", _PATH)


def test_one_parent_and_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20261211_clientes_contacto_vendedor"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_seeded_for_admin_only_and_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "ventas.editar_costo", "ventas_fuera")
            ]
            conn.execute(
                text("INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) VALUES (999, 1, true)")
            )
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table


@pytest.mark.postgres
def test_granted_to_dmendoza_and_nacho_as_users_not_their_roles() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert [tuple(r) for r in conn.execute(text(_OVERRIDES))] == [("dmendoza", True), ("nacho", True)]
            [motivo] = conn.execute(text("SELECT DISTINCT motivo FROM usuarios_permisos_override")).scalars()
            assert "20261221_ventas_editar_costo_permiso" in motivo
        run_migration(eng, "upgrade", _PATH)  # idempotent: a second run adds nothing
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar_one() == 2
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar_one() == 0


@pytest.mark.postgres
def test_a_missing_user_is_skipped_and_an_existing_decision_is_kept() -> None:
    def build(eng) -> None:
        _stubs(eng, "INSERT INTO usuarios (username) VALUES ('nacho')")
        with eng.begin() as conn:  # an admin already denied it to nacho by hand: the migration does not override that
            conn.execute(text("INSERT INTO permisos (codigo) VALUES ('ventas.editar_costo')"))
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT u.id, p.id, false FROM usuarios u, permisos p"
                )
            )
        run_migration(eng, "upgrade", _PATH)

    with throwaway_schema(build) as eng:
        with eng.connect() as conn:
            assert [tuple(r) for r in conn.execute(text(_OVERRIDES))] == [("nacho", False)]
