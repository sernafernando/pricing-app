"""`20270200_wa_line_number`: the line's number and the linking attempt, all nullable (existing lines read NULL). The
downgrade drops them and keeps the rows."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.migrations.test_migration_20270155_tn_push_pendiente_postgres import _columnas
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270200_wa_line_number"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
COLUMNS = {
    "numero": ("character varying", "YES"),
    "vinculando_usuario_id": ("integer", "YES"),
    "vinculando_desde": ("timestamp with time zone", "YES"),
    "vinculando_qr_at": ("timestamp with time zone", "YES"),
    "vinculando_qr_usuario_id": ("integer", "YES"),
}


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO usuarios VALUES (1)"))
        conn.execute(text("CREATE TABLE whatsapp_phones (id INTEGER PRIMARY KEY, label VARCHAR(100))"))
        conn.execute(text("INSERT INTO whatsapp_phones VALUES (7, 'General')"))
    run_migration(eng, "upgrade", _PATH)


@pytest.mark.postgres
def test_adds_the_nullable_columns_and_the_downgrade_drops_them() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            columnas = _columnas(conn, "whatsapp_phones")
            assert {c: columnas[c] for c in COLUMNS} == COLUMNS
            assert conn.execute(text("SELECT numero FROM whatsapp_phones WHERE id = 7")).scalar() is None
            conn.execute(text("UPDATE whatsapp_phones SET vinculando_usuario_id = 1, vinculando_qr_usuario_id = 1"))
            conn.execute(text("DELETE FROM usuarios"))  # the attempt goes, the line stays
            quien = "SELECT vinculando_usuario_id, vinculando_qr_usuario_id FROM whatsapp_phones"
            assert conn.execute(text(quien)).one() == (None, None)
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert set(_columnas(conn, "whatsapp_phones")) == {"id", "label"}
