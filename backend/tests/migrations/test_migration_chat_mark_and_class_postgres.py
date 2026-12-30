"""`20270226_chat_mark_and_class`: a WhatsApp chat's day keeps one class (Mi día) and one closing mark ("Listo" /
"Contactado por mail") as two rows; never two of either. Stored rows are untouched. The downgrade goes back to one row
per chat and day: where both exist the class stays. Runs in a throwaway Postgres schema. Invented data."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270226_chat_mark_and_class"
_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
_PATH = _VERSIONS / f"{REVISION}.py"
_BEFORE = ("20270119_crm_clasificaciones", "20270132_crm_conversacion_cierre", "20270136_mail_envios")
_STUBS = [
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, username VARCHAR(100) UNIQUE)",
    "CREATE TABLE anura_llamadas (id BIGSERIAL PRIMARY KEY)",
    "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY)",
    "CREATE TABLE mail_buzones (id SERIAL PRIMARY KEY)",
    "CREATE TABLE mail_mensajes (id BIGSERIAL PRIMARY KEY)",
    "INSERT INTO usuarios (username) VALUES ('demo')",
    "INSERT INTO whatsapp_chats (id) VALUES (1), (2)",
    "INSERT INTO mail_mensajes (id) VALUES (1)",
]
_ROWS = "SELECT whatsapp_chat_id, fecha::text, tipo FROM crm_clasificaciones ORDER BY id"


def _row(chat: int, tipo: str, fecha: str = "2026-12-09") -> str:
    return (
        "INSERT INTO crm_clasificaciones (usuario_id, fecha, origen, whatsapp_chat_id, tipo) "
        f"VALUES (1, '{fecha}', 'whatsapp', {chat}, '{tipo}')"
    )


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    for revision in _BEFORE:
        run_migration(eng, "upgrade", _VERSIONS / f"{revision}.py")
    with eng.begin() as conn:
        conn.execute(text(_row(1, "cotizacion")))
        conn.execute(text(_row(2, "no_correspondia")))


def _refused(eng, statement: str) -> None:
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(text(statement))


def test_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_one_class_and_one_mark_per_chat_and_day_and_back() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            before = conn.execute(text(_ROWS)).all()
        _refused(eng, _row(1, "no_correspondia"))  # what this migration is for
        run_migration(eng, "upgrade", _PATH)
        with eng.begin() as conn:
            assert conn.execute(text(_ROWS)).all() == before
            conn.execute(text(_row(1, "no_correspondia")))
            conn.execute(text(_row(2, "seguimiento")))
            conn.execute(text(_row(1, "contactado_mail", "2026-12-10")))
        _refused(eng, _row(1, "seguimiento"))  # a second class
        _refused(eng, _row(1, "contactado_mail"))  # a second mark, also of the other kind
        mail = (
            "INSERT INTO crm_clasificaciones (usuario_id, fecha, origen, mail_mensaje_id, tipo) "
            "VALUES (1, '2026-12-09', 'mail', 1, 'no_correspondia')"
        )
        with eng.begin() as conn:
            conn.execute(text(mail))
        _refused(eng, mail)  # a mail keeps its own rule

        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text(_ROWS)).all() == [
                (1, "2026-12-09", "cotizacion"),
                (2, "2026-12-09", "seguimiento"),
                (1, "2026-12-10", "contactado_mail"),
                (None, "2026-12-09", "no_correspondia"),
            ]
        _refused(eng, _row(1, "no_correspondia"))
