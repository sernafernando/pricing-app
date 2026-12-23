"""`20270179_wa_message_receipts`: nullable `whatsapp_messages.delivered_at` / `read_at` (timestamptz); existing rows read
NULL (no invented time). The downgrade drops them and keeps the rows."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.migrations.test_migration_20270155_tn_push_pendiente_postgres import _columnas
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270179_wa_message_receipts"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
COLUMNS = ("delivered_at", "read_at")


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE whatsapp_messages (id BIGINT PRIMARY KEY, ack SMALLINT)"))
        conn.execute(text("INSERT INTO whatsapp_messages VALUES (7, 3)"))
    run_migration(eng, "upgrade", _PATH)


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    [head] = scripts.get_heads()
    assert REVISION in {r.revision for r in scripts.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_adds_the_nullable_times_and_the_downgrade_drops_them() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            for column in COLUMNS:
                assert _columnas(conn, "whatsapp_messages")[column] == ("timestamp with time zone", "YES")
            assert tuple(conn.execute(text("SELECT delivered_at, read_at FROM whatsapp_messages")).one()) == (
                None,
                None,
            )
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert not set(COLUMNS) & set(_columnas(conn, "whatsapp_messages"))
            assert conn.execute(text("SELECT ack FROM whatsapp_messages WHERE id = 7")).scalar() == 3
