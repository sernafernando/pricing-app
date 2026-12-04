"""WAHA bandeja B1b (owner L-owner-0312-2/3/4): `whatsapp.responder` and `whatsapp.ver_todas_lineas` seeded for ADMIN;
user `dmendoza` gets `whatsapp.ver` and `whatsapp.ver_todas_lineas` as overrides (one manager reads every line); the `whatsapp_accesos_cliente` table keeps one live grant per user, customer and line. The downgrade removes
exactly that. Runs in a throwaway Postgres schema next to bare stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import exc, text

from tests.migrations.test_migration_whatsapp_ver_permiso_postgres import _STUBS
from tests.migrations.test_migration_whatsapp_ver_permiso_postgres import _PATH as _VER_PATH
from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270102_whatsapp_responder_accesos"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_GRANTED = (
    "SELECT r.codigo, p.codigo FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY 2"
)
_OVERRIDES = (
    "SELECT u.username, p.codigo FROM usuarios_permisos_override o "
    "JOIN usuarios u ON u.id = o.usuario_id JOIN permisos p ON p.id = o.permiso_id ORDER BY 1, 2"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
        conn.execute(text("CREATE TABLE whatsapp_phones (id SERIAL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO whatsapp_phones DEFAULT VALUES"))
    run_migration(eng, "upgrade", _VER_PATH)
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_whatsapp_ver_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270101_whatsapp_ver_permiso"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_permissions_dmendoza_overrides_grants_table_and_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "whatsapp.responder"),
                ("ADMIN", "whatsapp.ver"),
                ("ADMIN", "whatsapp.ver_todas_lineas"),
            ]
            ver = "SELECT descripcion FROM permisos WHERE codigo = 'whatsapp.ver'"
            assert "whatsapp.responder" in conn.execute(text(ver)).scalar_one()
            assert [tuple(r) for r in conn.execute(text(_OVERRIDES))] == [
                ("dmendoza", "whatsapp.ver"),
                ("dmendoza", "whatsapp.ver_todas_lineas"),
            ]
            alta = (
                "INSERT INTO whatsapp_accesos_cliente (usuario_id, cust_id, phone_id, revocado_at) "
                "VALUES (2, 100, 1, {})"
            )
            conn.execute(text(alta.format("NOW()")))  # a revoked one stays as history
            conn.execute(text(alta.format("NULL")))
        with pytest.raises(exc.IntegrityError), eng.begin() as conn:
            conn.execute(text(alta.format("NULL")))  # a second live grant for the same user, customer and line

        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            # whatsapp.ver belongs to the previous migration: only dmendoza's override of it goes.
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [("ADMIN", "whatsapp.ver")]
            assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar_one() == 0
            assert "no se envían" in conn.execute(text(ver)).scalar_one()
            assert conn.execute(text("SELECT to_regclass('whatsapp_accesos_cliente')")).scalar_one() is None
