"""`20270206_wa_contact_cards`: nullable `whatsapp_messages.contactos` (jsonb); the rows already there read NULL. The
downgrade drops it and keeps the rows."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.migrations.test_migration_20270155_tn_push_pendiente_postgres import _columnas
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270206_wa_contact_cards"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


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
def test_adds_the_nullable_column_and_the_downgrade_drops_it() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert _columnas(conn, "whatsapp_messages")["contactos"] == ("jsonb", "YES")
            assert conn.execute(text("SELECT contactos FROM whatsapp_messages")).scalar() is None
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert "contactos" not in _columnas(conn, "whatsapp_messages")
            assert conn.execute(text("SELECT ack FROM whatsapp_messages WHERE id = 7")).scalar() == 3
