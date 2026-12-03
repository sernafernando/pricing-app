"""`clientes.escuchar_llamadas` (anura stage 2, S8): listening to an Anura recording from the customer panel is seeded
for ADMIN only (no user grants), and removed on downgrade together with any grant an admin added later. Runs in a
throwaway Postgres schema next to bare stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20261231_clientes_escuchar_llamadas_permiso"
CODIGO = "clientes.escuchar_llamadas"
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
    "INSERT INTO usuarios (username) VALUES ('dmendoza'), ('nacho')",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria, p.es_critico FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_gbp_vendedor_migration_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert (
        script.get_revision(REVISION).down_revision == "20261230_usuarios_vendedor_gbp"
    )  # #2461, head of the chain at merge time
    [head] = script.get_heads()  # a later migration may sit on top; a stale parent would leave two heads
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_seeded_for_admin_only_and_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [("ADMIN", CODIGO, "clientes", True)]
            assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar_one() == 0
            # An admin grants it to a user later: the downgrade removes that grant too.
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT u.id, p.id, true FROM usuarios u, permisos p WHERE u.username = 'nacho'"
                )
            )
        run_migration(eng, "upgrade", _PATH)  # idempotent: a second run adds nothing
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar_one() == 1
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
