"""`20270114_odoo_avisos` (Odoo P8): the bell notices' own state, three new tables and no change to existing data:
the last check per user, the per-user snapshot of tasks and events, and the sent-notice dedupe (unique per user).
The downgrade drops the three. Runs in a throwaway Postgres schema next to a bare stand-in of `usuarios`."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270114_odoo_avisos"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_TABLAS = ("odoo_avisos_usuarios", "odoo_avisos_registros", "odoo_avisos_enviados")
_STUBS = [
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, username VARCHAR(100) UNIQUE)",
    "INSERT INTO usuarios (username) VALUES ('ana'), ('beto')",
]


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_odoo_users_migration() -> None:
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == (REVISION, "20270113_whatsapp_carpetas")


@pytest.mark.postgres
def test_upgrade_creates_the_three_tables_and_downgrade_drops_them() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text("INSERT INTO odoo_avisos_usuarios (usuario_id, revisado_el) VALUES (1, NOW())"))
            conn.execute(
                text(
                    "INSERT INTO odoo_avisos_registros (usuario_id, modelo, registro_id, etapa_id) "
                    "VALUES (1, 'tarea', 9, 11), (1, 'evento', 70, NULL)"
                )
            )
            conn.execute(text("INSERT INTO odoo_avisos_enviados (usuario_id, codigo) VALUES (1, 'tarea_asignada:9')"))
            # the same notice for another user is fine; twice for one user is refused
            conn.execute(text("INSERT INTO odoo_avisos_enviados (usuario_id, codigo) VALUES (2, 'tarea_asignada:9')"))
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(
                        text("INSERT INTO odoo_avisos_enviados (usuario_id, codigo) VALUES (1, 'tarea_asignada:9')")
                    )
            assert conn.execute(text("SELECT creado_el IS NOT NULL FROM odoo_avisos_enviados LIMIT 1")).scalar_one()
            # a deleted user takes his notice state with him
            conn.execute(text("DELETE FROM usuarios WHERE id = 1"))
            for tabla in _TABLAS:
                cuenta = conn.execute(text(f"SELECT count(*) FROM {tabla} WHERE usuario_id = 1")).scalar_one()
                assert cuenta == 0, tabla
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for tabla in _TABLAS:
                assert conn.execute(text(f"SELECT to_regclass('{tabla}')")).scalar_one() is None, tabla
            assert conn.execute(text("SELECT count(*) FROM usuarios")).scalar_one() == 1
