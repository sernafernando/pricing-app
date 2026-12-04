"""metricas-vendedor-scope S3: Ventas por fuera's cost and markup as permissions of their own (`ventas_fuera.ver_costo`,
`ventas_fuera.ver_markup`; ganancia is the existing `ventas_fuera.ver_ganancia`, now the $ only). Defaults ADMIN and
GERENTE; the transition keeps what everyone sees today: whoever holds `ver_ganancia` keeps cost and markup, role grants
and user overrides alike (a denied override stays denied). `ver_ganancia`'s own grants are untouched. Removed on
downgrade with any later grant. Runs in a throwaway Postgres schema next to bare stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20261231_ventas_fuera_visibilidad"
COSTO, MARKUP = "ventas_fuera.ver_costo", "ventas_fuera.ver_markup"
VER, GANANCIA = "ventas_fuera.ver_metricas_pdf", "ventas_fuera.ver_ganancia"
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
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS'), ('SUPERADMIN')",
    "INSERT INTO usuarios (username) VALUES ('uno'), ('dos'), ('tres')",
    # Prod on 03/12: ver_ganancia for ADMIN, GERENTE, PRICING. GERENTE here lacks it to show the defaults give it the
    # figures anyway.
    f"INSERT INTO permisos (codigo, categoria, orden) VALUES ('{VER}', 'ventas_fuera', 27), "
    f"('{GANANCIA}', 'ventas_fuera', 25)",
    f"INSERT INTO roles_permisos_base SELECT r.id, p.id FROM roles r, permisos p WHERE p.codigo = '{GANANCIA}' "
    "AND r.codigo IN ('ADMIN', 'PRICING')",
    # A user given ver_ganancia by hand, and one denied it by hand.
    f"INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) SELECT u.id, p.id, true "
    f"FROM usuarios u, permisos p WHERE u.username = 'uno' AND p.codigo = '{GANANCIA}'",
    f"INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) SELECT u.id, p.id, false "
    f"FROM usuarios u, permisos p WHERE u.username = 'dos' AND p.codigo = '{GANANCIA}'",
]


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def _roles(conn, codigo: str) -> set:
    return {
        r[0]
        for r in conn.execute(
            text(
                "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
                "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = :c"
            ),
            {"c": codigo},
        )
    }


def _overrides(conn, codigo: str) -> set:
    return {
        tuple(r)
        for r in conn.execute(
            text(
                "SELECT u.username, o.concedido FROM usuarios_permisos_override o "
                "JOIN usuarios u ON u.id = o.usuario_id JOIN permisos p ON p.id = o.permiso_id WHERE p.codigo = :c"
            ),
            {"c": codigo},
        )
    }


def test_chains_on_the_listen_to_calls_permission_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20261231_clientes_escuchar_llamadas_permiso"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_defaults_and_the_transition_keep_what_everyone_sees_today() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            categorias = dict(conn.execute(text("SELECT codigo, categoria FROM permisos")).all())
            assert (categorias[COSTO], categorias[MARKUP]) == ("ventas_fuera", "ventas_fuera")
            for codigo in (COSTO, MARKUP):
                assert _roles(conn, codigo) == {"ADMIN", "GERENTE", "PRICING"}, codigo
                assert _overrides(conn, codigo) == {("uno", True), ("dos", False)}, codigo
            # ver_ganancia itself is untouched (prod GERENTE already holds it; a downgrade could not tell it apart).
            assert _roles(conn, GANANCIA) == {"ADMIN", "PRICING"}


@pytest.mark.postgres
def test_idempotent_and_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            antes = conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar_one()
        run_migration(eng, "upgrade", _PATH)  # a second run adds nothing
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar_one() == antes
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert {r[0] for r in conn.execute(text("SELECT codigo FROM permisos"))} == {VER, GANANCIA}
            assert _roles(conn, GANANCIA) == {"ADMIN", "PRICING"}
            assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar_one() == 2
