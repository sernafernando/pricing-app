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

from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import CrmClasificacion
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.services import whatsapp_accesos
from app.services.crm_whatsapp_conversaciones import Conversacion, conteo_por_dia, conversaciones
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappNumeroInterno.__table__,
    WhatsappFamiliar.__table__,
    WhatsappAccesoCliente.__table__,
    WhatsappEnvio.__table__,
    AnuraLlamada.__table__,
    CrmClasificacion.__table__,
]
ANA, BETO, CARLA = 1, 2, 3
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
            conn.execute(text("INSERT INTO usuarios (id) VALUES (1), (2), (3)"))
            conn.execute(text("CREATE TABLE mail_mensajes (id BIGINT PRIMARY KEY)"))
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
    if not from_me:  # as the reconcile keeps it
        chat.last_inbound_at = max(ts, chat.last_inbound_at or ts)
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


# --- A lent chat counts for whoever covers it (owner 30/12: "no debería computarse durante ese periodo") -------------

HORA = timedelta(hours=1)
UN_DIA = timedelta(days=1)


@pytest.fixture(autouse=True)
def todos_pueden_responder(monkeypatch):
    """Who may answer is the inbox's rule, tested there (`test_whatsapp_prestamos`)."""
    monkeypatch.setattr(whatsapp_accesos, "answerable", lambda db, loans: {a.id for a in loans})


def _prestar(db, phone, quien, desde, hasta=None, cust_id=None, revocado_at=None, responde=True, por=None):
    prestamo = WhatsappAccesoCliente(
        usuario_id=quien,
        phone_id=phone.id,
        cust_id=cust_id,
        puede_responder=responde,
        desde=desde,
        hasta=hasta,
        revocado_at=revocado_at,
        responder_phone_id=por.id if por else None,
    )
    db.add(prestamo)
    db.flush()
    return prestamo


def _dias(db, quien, desde=-1, hasta=5, ahora=MEDIODIA + 10 * UN_DIA):
    """`(day from DIA, minutes to answer or None)` of the person's conversations."""
    items = conversaciones(db, [quien], DIA + desde * UN_DIA, DIA + hasta * UN_DIA, ahora=ahora)
    return [((c.fecha - DIA).days, c.minutos_respuesta) for c in items if c.primer_entrante is not None]


@pytest.mark.parametrize("cust_id", [None, 501])
def test_while_the_loan_lasts_the_chat_is_in_the_day_of_who_covers_not_of_the_seller(db, lineas, cust_id):
    chat = _chat(db, lineas.ana, "5491100000001", cust_id=501)
    otro = _chat(db, lineas.ana, "5491100000002", cust_id=502)
    _prestar(db, lineas.ana, BETO, MEDIODIA, cust_id=cust_id)
    _mensaje(db, chat, MEDIODIA - HORA)  # before the loan: the seller's
    for c in (chat, otro):
        _mensaje(db, c, MEDIODIA + HORA)

    def de(quien):
        return {
            (c.whatsapp_chat_id, c.primer_entrante)
            for c in conversaciones(db, [quien], DIA, DIA, ahora=MEDIODIA + HORA)
        }

    antes, durante, ajeno = (chat.id, MEDIODIA - HORA), (chat.id, MEDIODIA + HORA), (otro.id, MEDIODIA + HORA)
    assert de(ANA) == ({antes, ajeno} if cust_id else {antes})
    assert de(BETO) == ({durante} if cust_id else {durante, ajeno})


def test_a_read_only_loan_moves_nothing(db, lineas):
    _mensaje(db, _chat(db, lineas.ana, "5491100000001"), MEDIODIA)
    _prestar(db, lineas.ana, BETO, MEDIODIA - UN_DIA, responde=False)

    assert (_dias(db, ANA), _dias(db, BETO)) == ([(0, None)], [])


def test_what_stays_unanswered_goes_back_to_the_seller_the_day_the_loan_ends(db, lineas):
    """The days of the vacation never count for the seller; from the end, minutes run from that moment."""
    chat = _chat(db, lineas.ana, "5491100000001")
    respondido = _chat(db, lineas.ana, "5491100000002")
    # «hasta» is stored as the last second of its day: DIA + 2 is still covered whole.
    ultimo_segundo = datetime(2026, 12, 12, 2, 59, 59, tzinfo=UTC)
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, hasta=ultimo_segundo)
    _mensaje(db, chat, MEDIODIA)
    _mensaje(db, chat, MEDIODIA + UN_DIA)
    _mensaje(db, respondido, MEDIODIA)
    _mensaje(db, respondido, MEDIODIA + timedelta(minutes=7), from_me=True)

    durante = MEDIODIA + 2 * UN_DIA
    assert (_dias(db, ANA, ahora=durante), _dias(db, BETO, ahora=durante)) == ([], [(0, None), (0, 7), (1, None)])
    assert (_dias(db, ANA), _dias(db, BETO)) == ([(3, None)], [(0, 7)])

    _mensaje(db, chat, ultimo_segundo + timedelta(minutes=30, seconds=1), from_me=True)
    assert (_dias(db, ANA), _dias(db, BETO)) == ([(3, 30)], [(0, 7)])
    # Asked for on its own, each day says the same.
    assert [_dias(db, ANA, d, d) for d in range(4)] == [[], [], [], [(3, 30)]]
    assert _dias(db, BETO, 1, 1) == []


def test_an_answer_by_another_line_answers_the_lent_chat(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000001")
    en_la_general = _chat(db, lineas.general, "5491100000001")
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA)
    _mensaje(db, chat, MEDIODIA)
    _mensaje(db, en_la_general, MEDIODIA + timedelta(minutes=12), from_me=True)
    [mensaje_id] = db.query(WhatsappMessage.id).filter_by(chat_id=en_la_general.id).one()
    db.add(
        WhatsappEnvio(
            client_id="c-1",
            usuario_id=BETO,
            chat_id=chat.id,
            via_phone_id=lineas.general.id,
            texto="hola",
            estado="enviado",
            mensaje_id=mensaje_id,
        )
    )
    db.flush()

    assert (_dias(db, ANA), _dias(db, BETO)) == ([], [(0, 12)])


@pytest.mark.parametrize("a_quien", [BETO, CARLA])
def test_a_loan_changed_that_same_day_passes_what_waits_to_the_new_one_not_to_the_seller(db, lineas, a_quien):
    """Changing a loan is taking it away and giving it again."""
    chat = _chat(db, lineas.ana, "5491100000001")
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, revocado_at=MEDIODIA + HORA)
    _prestar(db, lineas.ana, a_quien, MEDIODIA + HORA + timedelta(minutes=2))
    _mensaje(db, chat, MEDIODIA)

    assert _dias(db, ANA) == []
    assert _dias(db, a_quien) == [(0, None)]
    assert a_quien == BETO or _dias(db, BETO) == []


def test_what_waits_through_two_loans_reaches_the_seller_at_the_end_of_the_second(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000001")
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, revocado_at=MEDIODIA + HORA)
    _prestar(db, lineas.ana, CARLA, MEDIODIA + 2 * HORA, revocado_at=MEDIODIA + 2 * UN_DIA)
    _mensaje(db, chat, MEDIODIA)

    assert (_dias(db, BETO), _dias(db, CARLA), _dias(db, ANA)) == ([], [], [(2, None)])
    # The same day by day, as Mi día reads it: the first loan is over long before the last day.
    assert [_dias(db, ANA, d, d) for d in range(3)] == [[], [], [(2, None)]]


@pytest.mark.parametrize("contestado", [None, 3], ids=["unanswered", "answered-later"])
@pytest.mark.parametrize("cambio", ["once", "twice", "customer-then-line", "then-another-person", "then-ends"])
def test_a_loan_changed_on_a_later_day_shows_the_same_day_by_day_as_in_a_range(db, lineas, cambio, contestado):
    """Taken away and given again days after the customer wrote (what the help says to do to change a loan): the day of
    the message knows nothing of the later loans unless they are read too, and the chat was on nobody's day."""
    chat = _chat(db, lineas.ana, "5491100000001", cust_id=501)
    minuto = timedelta(minutes=2)
    dia_2, dia_4 = MEDIODIA + 2 * UN_DIA, MEDIODIA + 4 * UN_DIA
    if cambio == "customer-then-line":  # both at once for a while, the same person
        _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, cust_id=501, revocado_at=dia_2)
        _prestar(db, lineas.ana, BETO, MEDIODIA + UN_DIA)
    else:
        _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, revocado_at=dia_2)
        fin = None if cambio == "once" else dia_4
        _prestar(db, lineas.ana, BETO, dia_2 + minuto, revocado_at=fin)
        if cambio in ("twice", "then-another-person"):
            _prestar(db, lineas.ana, BETO if cambio == "twice" else CARLA, dia_4 + minuto)
    _mensaje(db, chat, MEDIODIA)
    if contestado:
        _mensaje(db, chat, MEDIODIA + contestado * UN_DIA, from_me=True)

    minutos = contestado * 24 * 60 if contestado else None
    esperado = {ANA: [], BETO: [(0, minutos)], CARLA: []}
    if contestado is None and cambio == "then-another-person":
        esperado = {ANA: [], BETO: [], CARLA: [(4, None)]}
    if contestado is None and cambio == "then-ends":
        esperado = {ANA: [(4, None)], BETO: [], CARLA: []}
    for quien, items in esperado.items():
        assert _dias(db, quien) == items, (quien, "range")
        assert [i for d in range(-1, 6) for i in _dias(db, quien, d, d)] == items, (quien, "day by day")
        assert _dias(db, quien, 0, 1) + _dias(db, quien, 2, 5) == items, (quien, "two ranges")


@pytest.mark.parametrize("respondio", [True, False])
def test_a_live_loan_nobody_can_answer_gives_what_waits_back_to_the_seller_today(db, lineas, monkeypatch, respondio):
    """As in the inbox: who covered was deactivated, or lost a permission. What they answered stays theirs."""
    chat = _chat(db, lineas.ana, "5491100000001")
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA)
    _mensaje(db, chat, MEDIODIA)
    if respondio:
        _mensaje(db, chat, MEDIODIA + timedelta(minutes=5), from_me=True)
    monkeypatch.setattr(whatsapp_accesos, "answerable", lambda db, loans: set())
    ahora = MEDIODIA + 2 * UN_DIA

    esperado = ([], [(0, 5)]) if respondio else ([(2, None)], [])
    assert (_dias(db, ANA, ahora=ahora), _dias(db, BETO, ahora=ahora)) == esperado


def test_a_customers_loan_wins_over_the_whole_lines(db, lineas):
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA)
    _prestar(db, lineas.ana, CARLA, MEDIODIA - 2 * HORA, cust_id=501)
    _mensaje(db, _chat(db, lineas.ana, "5491100000001", cust_id=501), MEDIODIA)
    _mensaje(db, _chat(db, lineas.ana, "5491100000002"), MEDIODIA)

    assert (len(_dias(db, BETO)), len(_dias(db, CARLA)), _dias(db, ANA)) == (1, 1, [])


@pytest.mark.parametrize("cuando,vuelve", [(HORA, False), (3 * UN_DIA, True)], ids=["during", "after"])
def test_a_chat_closed_during_the_loan_does_not_come_back(db, lineas, cuando, vuelve):
    chat = _chat(db, lineas.ana, "5491100000001")
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, revocado_at=MEDIODIA + 2 * UN_DIA)
    _mensaje(db, chat, MEDIODIA)
    db.add(
        CrmClasificacion(
            usuario_id=BETO,
            fecha=DIA,
            origen="whatsapp",
            whatsapp_chat_id=chat.id,
            tipo="no_correspondia",
            clasificado_at=MEDIODIA + cuando,
        )
    )
    db.flush()

    assert (_dias(db, ANA), _dias(db, BETO)) == (([(2, None)], []) if vuelve else ([], [(0, None)]))
    if vuelve:  # and closing it from the inbox closes the seller's item
        [item] = conversaciones(db, [ANA], DIA + 2 * UN_DIA, DIA + 2 * UN_DIA)
        assert (item.fecha_cierre, item.vale_cierre(MEDIODIA + cuando), item.vale_cierre(MEDIODIA)) == (
            DIA,
            True,
            False,
        )


def test_familiar_chats_never_count_for_who_covers_either(db, lineas):
    familiar = _chat(db, lineas.ana, "5491100000008", "Mamá")
    db.add(WhatsappFamiliar(phone_id=lineas.ana.id, numero="5491100000008", duenio_usuario_id=ANA))
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, revocado_at=MEDIODIA + HORA)
    _mensaje(db, familiar, MEDIODIA)

    assert conversaciones(db, [ANA, BETO], DIA, DIA) == []


@pytest.mark.parametrize("termino", [False, True], ids=["live", "over"])
def test_a_familiar_of_the_line_the_answers_leave_by_stays_in_the_sellers_day(db, lineas, termino):
    """Who covers can't answer it: only that chat stays with the seller, the others of the line move."""
    chat = _chat(db, lineas.ana, "5491100000001", cust_id=501)
    otro = _chat(db, lineas.ana, "5491100000002", cust_id=501)
    db.add(WhatsappFamiliar(phone_id=lineas.beto.id, numero=chat.peer_phone, duenio_usuario_id=BETO))
    fin = MEDIODIA + UN_DIA if termino else None
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, revocado_at=fin, por=lineas.beto)
    for c in (chat, otro):
        _mensaje(db, c, MEDIODIA)
    _mensaje(db, otro, MEDIODIA + timedelta(minutes=5), from_me=True)

    assert (_dias(db, ANA), _dias(db, BETO)) == ([(0, None)], [(0, 5)])


def test_the_customers_loan_decides_and_another_person_may_still_cover_the_familiar_chat(db, lineas):
    chat = _chat(db, lineas.ana, "5491100000001", cust_id=501)
    db.add(WhatsappFamiliar(phone_id=lineas.beto.id, numero=chat.peer_phone, duenio_usuario_id=BETO))
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, cust_id=501, por=lineas.beto)
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA)  # the whole line too: the customer's one decides
    _mensaje(db, chat, MEDIODIA)
    assert (_dias(db, ANA), _dias(db, BETO)) == ([(0, None)], [])

    _prestar(db, lineas.ana, CARLA, MEDIODIA - HORA)
    assert (_dias(db, ANA), _dias(db, BETO), _dias(db, CARLA)) == ([], [], [(0, None)])


def test_a_customers_loan_nobody_can_answer_today_goes_to_the_seller_whatever_else_was_lent(db, lineas, monkeypatch):
    chat = _chat(db, lineas.ana, "5491100000001", cust_id=501)
    malo = _prestar(db, lineas.ana, BETO, MEDIODIA - HORA, cust_id=501, por=lineas.beto)
    _prestar(db, lineas.ana, BETO, MEDIODIA - HORA)
    _mensaje(db, chat, MEDIODIA)
    monkeypatch.setattr(whatsapp_accesos, "answerable", lambda db, loans: {a.id for a in loans} - {malo.id})
    ahora = MEDIODIA + 2 * UN_DIA
    assert (_dias(db, ANA, ahora=ahora), _dias(db, BETO, ahora=ahora)) == ([(2, None)], [])
