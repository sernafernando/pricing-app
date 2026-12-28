"""`20270211_logistics_zones`: both tables empty (every logistics does everything) and `cp_cordones.barrio` NULL; the
downgrade takes them away and keeps the postal codes."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.migrations.test_migration_20270155_tn_push_pendiente_postgres import _columnas
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20270211_logistics_zones.py"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE logisticas (id SERIAL PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE usuarios (id SERIAL PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE cp_cordones (codigo_postal VARCHAR(10), cordon VARCHAR(50))"))
        conn.execute(text("INSERT INTO cp_cordones VALUES ('1814', 'Cordón 3')"))
        conn.execute(text("INSERT INTO logisticas VALUES (1)"))
    run_migration(eng, "upgrade", _PATH)


@pytest.mark.postgres
def test_starts_empty_and_the_downgrade_keeps_the_postal_codes() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM logistica_cp_apagado")).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM logistica_zona_cambios")).scalar() == 0
            assert conn.execute(text("SELECT barrio FROM cp_cordones")).scalar() is None
            conn.execute(text("INSERT INTO logistica_cp_apagado (logistica_id, codigo_postal) VALUES (1, '1814')"))
            conn.execute(text("DELETE FROM logisticas"))
            assert conn.execute(text("SELECT count(*) FROM logistica_cp_apagado")).scalar() == 0
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert "barrio" not in _columnas(conn, "cp_cordones")
            assert conn.execute(text("SELECT cordon FROM cp_cordones")).scalar() == "Cordón 3"
            assert conn.execute(text("SELECT to_regclass('logistica_cp_apagado')")).scalar() is None
