"""A reply's quote on PostgreSQL (owner 09/12: "Mensaje citado / Mensaje no disponible" on a reply to a message that is
in the conversation). WAHA GOWS gives `replyTo.id` as the bare WhatsApp id; a stored `waha_id` is
`<fromMe>_<chat jid>_<id>[_<participant>]`. The quote is matched on read by LIKE with escaped metacharacters, and two
rows sharing a bare id resolve the same way on every read. Ids are made up (the repository is public)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from app.services.whatsapp_bandeja import _cita_de, _citados
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_TABLES = ("roles", "usuarios", "whatsapp_phones", "whatsapp_chats", "whatsapp_messages")
AHORA = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
JID = "5491100000009@c.us"


@pytest.fixture()
def db():
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    engine = create_engine(POSTGRES_TEST_URL)
    connection = engine.connect()
    transaction = connection.begin()
    tables = [Base.metadata.tables[name] for name in _TABLES]
    Base.metadata.create_all(bind=connection, tables=tables, checkfirst=True)
    session = sessionmaker(bind=connection, autoflush=False)()
    yield session
    session.close()
    transaction.rollback()
    connection.close()
    engine.dispose()


@pytest.fixture()
def chats(db):
    phone = WhatsappPhone(session="Citas_PG", label="Citas")
    db.add(phone)
    db.flush()
    uno, otro = (
        WhatsappChat(phone_id=phone.id, chat_key=k, jid=k, peer_phone=k[:13], is_group=False)
        for k in ("5491100000009@c.us", "5491100000008@c.us")
    )
    db.add_all([uno, otro])
    db.flush()
    return phone, uno, otro


def _msg(db, phone, chat, waha_id, hace, de_mi, texto, cita=None):
    m = WhatsappMessage(
        waha_id=waha_id,
        phone_id=phone.id,
        chat_id=chat.id,
        ts=AHORA - hace,
        from_me=de_mi,
        body=texto,
        reply_to_waha_id=cita,
        has_media=False,
    )
    db.add(m)
    db.flush()
    return m


def test_the_bare_id_finds_the_stored_row_in_its_chat_only_and_an_underscore_is_no_wildcard(db, chats):
    phone, uno, otro = chats
    _msg(db, phone, uno, f"false_{JID}_AC95D61C398F1FB3F0A10F097A691CD7", timedelta(days=1), False, "¿Hay stock?")
    _msg(db, phone, otro, "false_5491100000008@c.us_3EB0OTRO00000001", timedelta(days=1), False, "Otro chat")
    # "_" in a quoted id is literal: "AB_CD" must not match "ABXCD".
    _msg(db, phone, uno, f"false_{JID}_ABXCD", timedelta(hours=3), False, "Parecido")
    ids = {"AC95D61C398F1FB3F0A10F097A691CD7", "3EB0OTRO00000001", "AB_CD"}
    citados = _citados(db, uno.id, ids)
    assert [q.body for q in citados["AC95D61C398F1FB3F0A10F097A691CD7"]] == ["¿Hay stock?"]
    assert "3EB0OTRO00000001" not in citados and "AB_CD" not in citados


def test_two_rows_sharing_a_bare_id_resolve_to_the_other_side_of_the_reply_every_time(db, chats):
    phone, uno, _ = chats
    _msg(db, phone, uno, f"true_{JID}_3EB0DUPLICADO0002", timedelta(days=2), True, "Nuestro")
    _msg(db, phone, uno, f"false_{JID}_3EB0DUPLICADO0002", timedelta(days=1), False, "Del cliente")
    nuestra = _msg(db, phone, uno, f"true_{JID}_3EB0R1", timedelta(minutes=5), True, "Le respondo", "3EB0DUPLICADO0002")
    suya = _msg(db, phone, uno, f"false_{JID}_ACR2", timedelta(minutes=4), False, "Te contesto", "3EB0DUPLICADO0002")
    for _ in range(3):
        candidatos = _citados(db, uno.id, {"3EB0DUPLICADO0002"})["3EB0DUPLICADO0002"]
        assert [q.body for q in candidatos] == ["Nuestro", "Del cliente"]  # oldest first
        assert _cita_de(nuestra, candidatos).body == "Del cliente"
        assert _cita_de(suya, candidatos).body == "Nuestro"


def test_group_rows_with_a_participant_suffix_resolve_to_the_oldest(db, chats):
    phone, uno, _ = chats
    g = "120363000000000001@g.us"
    _msg(db, phone, uno, f"false_{g}_3EB0GRUPO0001_111@lid", timedelta(hours=3), False, "Primero")
    _msg(db, phone, uno, f"false_{g}_3EB0GRUPO0001_222@lid", timedelta(hours=2), False, "Segundo")
    nuestra = _msg(db, phone, uno, f"true_{g}_3EB0R3_000@lid", timedelta(minutes=1), True, "Ok", "3EB0GRUPO0001")
    candidatos = _citados(db, uno.id, {"3EB0GRUPO0001"})["3EB0GRUPO0001"]
    assert _cita_de(nuestra, candidatos).body == "Primero"
