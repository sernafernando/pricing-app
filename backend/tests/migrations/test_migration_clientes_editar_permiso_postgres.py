"""`clientes.editar` (#2742 verify): editing a customer's main data in the Clientes card asked only a login. The new
permission is granted to every role and every user override that grants `clientes.ver` today, so nobody loses the
edit they have; the downgrade removes it with every grant. Runs in a throwaway Postgres schema next to bare
stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270153_clientes_editar_permiso"
CODIGO = "clientes.editar"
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
    "INSERT INTO usuarios (username) VALUES ('con_override'), ('con_quita'), ('sin_nada')",
    "INSERT INTO permisos (codigo, nombre, categoria, orden, es_critico) "
    "VALUES ('clientes.ver', 'Ver clientes', 'clientes', 80, false)",
    # Today: ADMIN and GERENTE see Clientes by role; one user by an override; another has it taken away.
    "INSERT INTO roles_permisos_base (rol_id, permiso_id) SELECT r.id, p.id FROM roles r, permisos p "
    "WHERE r.codigo IN ('ADMIN', 'GERENTE')",
    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) SELECT u.id, p.id, true "
    "FROM usuarios u, permisos p WHERE u.username = 'con_override'",
    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) SELECT u.id, p.id, false "
    "FROM usuarios u, permisos p WHERE u.username = 'con_quita'",
]
_ROLES = (
    "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
    "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = :codigo ORDER BY r.codigo"
)
_OVERRIDES = (
    "SELECT u.username, o.concedido FROM usuarios_permisos_override o JOIN usuarios u ON u.id = o.usuario_id "
    "JOIN permisos p ON p.id = o.permiso_id WHERE p.codigo = :codigo ORDER BY u.username"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_main_head_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270148_mail_carpetas"  # head of main when released (#2732)
    [head] = script.get_heads()  # a later migration may sit on top; a stale parent would leave two heads
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_granted_where_clientes_ver_is_granted_and_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            fila = conn.execute(
                text("SELECT nombre, categoria, es_critico FROM permisos WHERE codigo = :c"), {"c": CODIGO}
            ).one()
            assert tuple(fila) == ("Editar datos de clientes", "clientes", False)
            assert [r[0] for r in conn.execute(text(_ROLES), {"codigo": CODIGO})] == ["ADMIN", "GERENTE"]
            assert [tuple(r) for r in conn.execute(text(_OVERRIDES), {"codigo": CODIGO})] == [
                ("con_override", True),
                ("con_quita", False),
            ]
        run_migration(eng, "upgrade", _PATH)  # idempotent: a second run adds nothing
        with eng.connect() as conn:
            assert len(list(conn.execute(text(_ROLES), {"codigo": CODIGO}))) == 2
            assert len(list(conn.execute(text(_OVERRIDES), {"codigo": CODIGO}))) == 2
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = :c"), {"c": CODIGO}).scalar() == 0
            assert list(conn.execute(text(_ROLES), {"codigo": CODIGO})) == []
            assert list(conn.execute(text(_OVERRIDES), {"codigo": CODIGO})) == []
            # clientes.ver itself is untouched.
            assert [r[0] for r in conn.execute(text(_ROLES), {"codigo": "clientes.ver"})] == ["ADMIN", "GERENTE"]


@pytest.mark.postgres
def test_a_user_whose_role_sees_clientes_but_whose_override_takes_it_away_does_not_get_the_edit() -> None:
    # con_quita has clientes.ver revoked by an override: whatever role they have, clientes.editar is revoked too.
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            revocado = conn.execute(
                text(
                    "SELECT o.concedido FROM usuarios_permisos_override o JOIN usuarios u ON u.id = o.usuario_id "
                    "JOIN permisos p ON p.id = o.permiso_id WHERE u.username = 'con_quita' AND p.codigo = :c"
                ),
                {"c": CODIGO},
            ).scalar_one()
            assert revocado is False
            assert "GERENTE" in [r[0] for r in conn.execute(text(_ROLES), {"codigo": CODIGO})]
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar() == 2  # clientes.ver
