"""`20270184_wa_unread` (unread per user): two new tables, nobody's count started (it does when
they first open the inbox, so whoever gets WhatsApp later starts at 0 too), and the index the count reads, one row per user and chat, gone with the user or the chat;
the downgrade removes both. Runs in a throwaway Postgres schema."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270184_wa_unread"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


def _build(eng) -> None:
    with eng.begin() as conn:
        for sentencia in (
            "CREATE TABLE usuarios (id SERIAL PRIMARY KEY)",
            "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY)",
            "CREATE TABLE whatsapp_messages (id BIGSERIAL PRIMARY KEY, chat_id BIGINT)",
            "INSERT INTO usuarios DEFAULT VALUES",
            "INSERT INTO whatsapp_chats DEFAULT VALUES",
        ):
            conn.execute(text(sentencia))
    run_migration(eng, "upgrade", _PATH)


def test_the_chain_keeps_a_single_head() -> None:
    script = _script_directory()
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_one_row_per_user_and_chat_removed_with_them_and_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM whatsapp_unread_starts")).scalar_one() == 0
            assert conn.execute(text("SELECT to_regclass('ix_whatsapp_messages_chat_id_id')")).scalar_one() is not None
            conn.execute(text("INSERT INTO whatsapp_unread_starts (user_id, start_message_id) VALUES (1, 0)"))
            conn.execute(text("INSERT INTO whatsapp_chat_reads (user_id, chat_id) VALUES (1, 1)"))
            fila = conn.execute(text("SELECT last_read_message_id, marked_unread FROM whatsapp_chat_reads")).one()
            assert tuple(fila) == (0, False)
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO whatsapp_chat_reads (user_id, chat_id) VALUES (1, 1)"))
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM usuarios"))
            for tabla in ("whatsapp_unread_starts", "whatsapp_chat_reads"):
                assert conn.execute(text(f"SELECT count(*) FROM {tabla}")).scalar_one() == 0
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('whatsapp_chat_reads')")).scalar_one() is None
            assert conn.execute(text("SELECT to_regclass('whatsapp_unread_starts')")).scalar_one() is None
            assert conn.execute(text("SELECT to_regclass('ix_whatsapp_messages_chat_id_id')")).scalar_one() is None
