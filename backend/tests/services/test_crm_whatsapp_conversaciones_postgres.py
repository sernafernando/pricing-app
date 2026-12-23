"""The seller's WhatsApp conversations for Actividad diaria (handoffs/crm-d4-plan.md §9, owner L3): one item per chat
and Buenos Aires day when the chat has at least one message that day on a line the seller owns
(`whatsapp_phones.owner_usuario_id`). Internal numbers and familiar chats are left out. Invented numbers and names."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from itertools import count
from types import SimpleNamespace
from typing import Iterator
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.whatsapp import (
    WhatsappChat,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.services.crm_whatsapp_conversaciones import Conversacion, conteo_por_dia, conversaciones
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappNumeroInterno.__table__,
    WhatsappFamiliar.__table__,
]
ANA, BETO = 1, 2
DIA = date(2026, 12, 9)
BA = ZoneInfo("America/Argentina/Buenos_Aires")
# Noon in Buenos Aires (UTC-3) on DIA.
MEDIODIA = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
_ids = count(1)


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"crm_wa_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios (id) VALUES (1), (2)"))
            for table in _TABLES:
                table.create(bind=conn)
        session = sessionmaker(bind=engine)()
        yield session
    finally:
        if session is not None:
            session.close()
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture()
def lineas(db):
    ana = WhatsappPhone(session="Ana_Prueba", label="Ana", sm_id=31, owner_usuario_id=ANA)
    beto = WhatsappPhone(session="Beto_Prueba", label="Beto", sm_id=32, owner_usuario_id=BETO)
    general = WhatsappPhone(session="General_Prueba", label="General")
    db.add_all([ana, beto, general])
    db.flush()
    return SimpleNamespace(ana=ana, beto=beto, general=general)


def _chat(db, phone, numero, nombre=None, cust_id=None):
    chat = WhatsappChat(
        phone_id=phone.id,
        chat_key=numero,
        jid=f"{numero}@c.us",
        peer_phone=numero,
        contact_name=nombre,
        is_group=False,
        cust_id=cust_id,
        link_status="vinculado" if cust_id else "pendiente",
    )
    db.add(chat)
    db.flush()
    return chat


def _mensaje(db, chat, ts, from_me=False):
    db.add(
        WhatsappMessage(
            waha_id=f"w-{next(_ids):05d}",
            phone_id=chat.phone_id,
            chat_id=chat.id,
            from_me=from_me,
            ts=ts,
            body="hola",
        )
    )
    db.flush()


def test_a_chat_with_messages_on_the_sellers_line_is_one_conversation_that_day(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000001", "Cliente Uno", cust_id=501)
    _mensaje(db, chat, MEDIODIA)
    _mensaje(db, chat, MEDIODIA + timedelta(minutes=5), from_me=True)
    _mensaje(db, chat, MEDIODIA + timedelta(hours=2))

    assert conversaciones(db, [ANA], DIA, DIA) == [
        Conversacion(
            usuario_id=ANA,
            fecha=DIA,
            whatsapp_chat_id=chat.id,
            cust_id=501,
            nombre="Cliente Uno",
            tuvo_respuesta=True,
            primer_entrante=MEDIODIA.astimezone(BA),
            primera_respuesta=(MEDIODIA + timedelta(minutes=5)).astimezone(BA),
        )
    ]


def test_an_unanswered_chat_is_in_the_list_without_a_reply_and_shows_its_number_without_a_name(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000002")
    _mensaje(db, chat, MEDIODIA)

    [item] = conversaciones(db, [ANA], DIA, DIA)
    assert (item.tuvo_respuesta, item.primer_entrante, item.primera_respuesta) == (False, MEDIODIA, None)
    assert (item.nombre, item.cust_id) == ("5491100000002", None)


def test_the_reply_is_the_sellers_first_message_after_the_customers_first_one_even_the_next_day(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000010")
    _mensaje(db, chat, MEDIODIA - timedelta(hours=3), from_me=True)  # the seller wrote first: not a reply
    _mensaje(db, chat, MEDIODIA)
    _mensaje(db, chat, MEDIODIA + timedelta(minutes=30))
    _mensaje(db, chat, MEDIODIA + timedelta(hours=20), from_me=True)  # next morning
    _mensaje(db, chat, MEDIODIA + timedelta(hours=21), from_me=True)

    [item] = conversaciones(db, [ANA], DIA, DIA)
    assert item.primer_entrante == MEDIODIA
    assert item.primera_respuesta == MEDIODIA + timedelta(hours=20)
    assert item.tuvo_respuesta is True


def test_times_come_in_buenos_aires_time(db, lineas):
    _mensaje(db, _chat(db, lineas.ana, "5491100000011"), MEDIODIA)

    [item] = conversaciones(db, [ANA], DIA, DIA)
    assert (item.primer_entrante.utcoffset(), item.primer_entrante.hour) == (timedelta(hours=-3), 12)


def test_a_chat_where_only_the_seller_wrote_is_in_the_list_with_nothing_to_answer(db, lineas):
    _mensaje(db, _chat(db, lineas.ana, "5491100000012"), MEDIODIA, from_me=True)

    [item] = conversaciones(db, [ANA], DIA, DIA)
    assert (item.primer_entrante, item.primera_respuesta, item.tuvo_respuesta) == (None, None, True)


def test_the_day_is_the_buenos_aires_day(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000003")
    _mensaje(db, chat, datetime(2026, 12, 10, 2, 59, tzinfo=UTC))  # 23:59 on the 9th in Buenos Aires
    _mensaje(db, chat, datetime(2026, 12, 10, 3, 0, tzinfo=UTC), from_me=True)  # 00:00 on the 10th

    items = conversaciones(db, [ANA], DIA, date(2026, 12, 10))
    assert [(i.fecha, i.primer_entrante is not None) for i in items] == [(DIA, True), (date(2026, 12, 10), False)]


def test_only_days_between_desde_and_hasta_both_included(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000004")
    for dias in (-1, 0, 1, 2):
        _mensaje(db, chat, MEDIODIA + timedelta(days=dias))

    items = conversaciones(db, [ANA], DIA, DIA + timedelta(days=1))
    assert [i.fecha for i in items] == [DIA, DIA + timedelta(days=1)]


def test_only_lines_the_seller_owns_count(db, lineas):
    propio = _chat(db, lineas.ana, "5491100000005")
    ajeno = _chat(db, lineas.beto, "5491100000005")
    compartido = _chat(db, lineas.general, "5491100000005")
    for chat in (propio, ajeno, compartido):
        _mensaje(db, chat, MEDIODIA, from_me=True)

    assert [i.whatsapp_chat_id for i in conversaciones(db, [ANA], DIA, DIA)] == [propio.id]
    assert [(i.usuario_id, i.whatsapp_chat_id) for i in conversaciones(db, [ANA, BETO], DIA, DIA)] == [
        (ANA, propio.id),
        (BETO, ajeno.id),
    ]


def test_internal_numbers_never_count_while_active(db, lineas):
    interno = _chat(db, lineas.ana, "5491100000006", "Depósito")
    baja = _chat(db, lineas.ana, "5491100000007", "Ex interno")
    db.add_all(
        [
            WhatsappNumeroInterno(phone="5491100000006", label="Depósito", active=True),
            WhatsappNumeroInterno(phone="5491100000007", label="Ex interno", active=False),
        ]
    )
    _mensaje(db, interno, MEDIODIA)
    _mensaje(db, baja, MEDIODIA)

    assert [i.whatsapp_chat_id for i in conversaciones(db, [ANA], DIA, DIA)] == [baja.id]


def test_familiar_chats_never_count_not_even_for_the_lines_owner(db, lineas):
    familiar = _chat(db, lineas.ana, "5491100000008", "Mamá")
    db.add(WhatsappFamiliar(phone_id=lineas.ana.id, numero="5491100000008", duenio_usuario_id=ANA))
    _mensaje(db, familiar, MEDIODIA, from_me=True)

    assert conversaciones(db, [ANA], DIA, DIA) == []


def test_conteo_por_dia_counts_conversations_per_seller_and_day(db, lineas):
    for n in range(3):
        _mensaje(db, _chat(db, lineas.ana, f"549110000001{n}"), MEDIODIA)
    _mensaje(db, _chat(db, lineas.beto, "5491100000020"), MEDIODIA + timedelta(days=1))

    items = conversaciones(db, [ANA, BETO], DIA, DIA + timedelta(days=1))
    assert conteo_por_dia(items) == {(ANA, DIA): 3, (BETO, DIA + timedelta(days=1)): 1}


def test_no_sellers_means_no_conversations(db, lineas):
    _mensaje(db, _chat(db, lineas.ana, "5491100000009"), MEDIODIA)

    assert conversaciones(db, [], DIA, DIA) == []


def test_response_minutes_only_for_answered_chats_that_needed_an_answer(db, lineas):
    contestado = _chat(db, lineas.ana, "5491100000013")
    _mensaje(db, contestado, MEDIODIA)
    _mensaje(db, contestado, MEDIODIA + timedelta(minutes=95, seconds=59), from_me=True)
    _mensaje(db, _chat(db, lineas.ana, "5491100000014"), MEDIODIA)  # unanswered
    _mensaje(db, _chat(db, lineas.ana, "5491100000015"), MEDIODIA, from_me=True)  # only the seller wrote

    assert [i.minutos_respuesta for i in conversaciones(db, [ANA], DIA, DIA)] == [95, None, None]


def test_group_chats_never_count(db, lineas):
    grupo = WhatsappChat(
        phone_id=lineas.ana.id,
        chat_key="120363000000000001",
        jid="120363000000000001@g.us",
        peer_phone="5491100000018",
        is_group=True,
    )
    db.add(grupo)
    db.flush()
    _mensaje(db, grupo, MEDIODIA)

    assert conversaciones(db, [ANA], DIA, DIA) == []


def test_chats_without_a_number_never_count(db, lineas):
    sin_numero = WhatsappChat(phone_id=lineas.ana.id, chat_key="lid-0001", jid="lid-0001@lid", is_group=False)
    db.add(sin_numero)
    db.flush()
    _mensaje(db, sin_numero, MEDIODIA)

    assert conversaciones(db, [ANA], DIA, DIA) == []


def test_inactive_lines_and_the_test_session_never_count(db, lineas):
    lineas.ana.active = False
    prueba = WhatsappPhone(session="TEST", label="Prueba", owner_usuario_id=BETO)
    db.add(prueba)
    db.flush()
    _mensaje(db, _chat(db, lineas.ana, "5491100000016"), MEDIODIA)
    _mensaje(db, _chat(db, prueba, "5491100000017"), MEDIODIA)

    assert conversaciones(db, [ANA, BETO], DIA, DIA) == []
