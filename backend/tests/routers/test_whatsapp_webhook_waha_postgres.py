"""`POST /api/whatsapp/webhook/waha` (owner L5, whatsapp-vendedores-tarea.md): WAHA tells Pricing about each message
instead of Pricing asking every 5 minutes.

Signed with HMAC-SHA512 of the raw body (`X-Webhook-Hmac`, key `WAHA_WEBHOOK_HMAC_KEY`): unsigned or badly signed is
401 and stores nothing. A good event answers 200 at once and is stored after the answer, idempotent on the message id
(the poller's own upsert), so a repeated event or the poller reading the same message never duplicates a row. A
message from a Pricing send (`whatsapp_envios`) is linked to it. Invented numbers, ids and texts.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Iterator, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.main import app
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappFamiliar, WhatsappMessage, WhatsappPhone
from app.routers.whatsapp_webhook import Ingesta, get_ingesta
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types
from tests.services.whatsapp import waha_payloads as p

pytestmark = pytest.mark.postgres

URL = "/api/whatsapp/webhook/waha"
CLAVE = "clave-de-prueba"
SESION = "Ventas_General"
PROPIO, AJENO = "5491100000860", "5491100000907"
AHORA = datetime(2026, 12, 9, 18, 0, tzinfo=UTC)
TS = int(AHORA.timestamp())
TABLES = [
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappEnvio.__table__,
    WhatsappFamiliar.__table__,  # the webhook asks whether an event's chat is a familiar one
]


class _Waha:
    """WAHA's GET-only reader: only the LID map is asked, and only when a message comes from an unmapped `@lid`."""

    def __init__(self) -> None:
        self.lids_pedidos = 0

    def lids(self, session: str) -> dict[str, str]:
        self.lids_pedidos += 1
        return {p.CUSTOMER_LID: p.CUSTOMER_PHONE}

    def close(self) -> None:
        pass


@pytest.fixture()
def sesiones() -> Iterator[Any]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(TABLES)
    schema = f"wa_hook_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    factory = sessionmaker(bind=engine)

    @contextmanager
    def sesion():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios (id) VALUES (1)"))
            for table in TABLES:
                table.create(bind=conn)
        with sesion() as db:
            db.add(WhatsappPhone(session=SESION, label="General", numero=PROPIO))
            db.commit()
        yield sesion
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture()
def waha() -> _Waha:
    return _Waha()


@pytest.fixture()
def client(sesiones, waha, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "WAHA_WEBHOOK_HMAC_KEY", CLAVE)
    app.dependency_overrides[get_ingesta] = lambda: Ingesta(
        session_factory=sesiones, client_factory=lambda: waha, now=lambda: AHORA
    )
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_ingesta, None)


def _evento(
    event: str, payload: dict[str, Any], *, session: str = SESION, cuando: datetime = AHORA, me: Optional[str] = PROPIO
) -> bytes:
    sobre = {
        "id": f"evt_{uuid.uuid4().hex[:12]}",
        "timestamp": int(cuando.timestamp() * 1000),
        "event": event,
        "session": session,
        "me": {"id": f"{me}@c.us", "pushName": "Ventas"} if me else None,
        "engine": "GOWS",
        "payload": payload,
    }
    return json.dumps(sobre).encode()


def _firma(cuerpo: bytes, clave: str = CLAVE) -> str:
    return hmac.new(clave.encode(), cuerpo, hashlib.sha512).hexdigest()


def _post(client: TestClient, cuerpo: bytes, firma: Optional[str] = "auto"):
    headers = {"Content-Type": "application/json", "X-Webhook-Hmac-Algorithm": "sha512"}
    if firma == "auto":
        firma = _firma(cuerpo)
    if firma is not None:
        headers["X-Webhook-Hmac"] = firma
    return client.post(URL, content=cuerpo, headers=headers)


def _mensajes(sesiones) -> list[tuple[str, Optional[int], bool]]:
    with sesiones() as db:
        filas = db.query(WhatsappMessage).order_by(WhatsappMessage.id).all()
        return [(m.waha_id, m.ack, m.from_me) for m in filas]


def _entrante(msg_id: str = "IN1", **kwargs: Any) -> dict[str, Any]:
    return p.message(msg_id, ts=TS, **kwargs)


# --- the signature ---------------------------------------------------------------------------------------------------


def test_an_unsigned_event_is_401_and_stores_nothing(client, sesiones) -> None:
    response = _post(client, _evento("message.any", _entrante()), firma=None)

    assert response.status_code == 401
    assert _mensajes(sesiones) == []


def test_a_bad_signature_is_401_and_stores_nothing(client, sesiones) -> None:
    cuerpo = _evento("message.any", _entrante())

    assert _post(client, cuerpo, firma=_firma(cuerpo, "otra-clave")).status_code == 401
    assert _post(client, cuerpo, firma="00" * 64).status_code == 401
    assert _mensajes(sesiones) == []


def test_a_body_changed_after_signing_is_401(client, sesiones) -> None:
    cuerpo = _evento("message.any", _entrante())
    firma = _firma(cuerpo)

    response = _post(client, cuerpo.replace(b'"IN1', b'"IN2'), firma=firma)

    assert response.status_code == 401
    assert _mensajes(sesiones) == []


def test_without_a_configured_key_nothing_is_accepted(client, sesiones, monkeypatch) -> None:
    monkeypatch.setattr(settings, "WAHA_WEBHOOK_HMAC_KEY", None)

    response = _post(client, _evento("message.any", _entrante()))

    assert response.status_code == 503
    assert _mensajes(sesiones) == []


def test_a_non_ascii_signature_is_401(client, sesiones) -> None:
    cuerpo = _evento("message", _entrante())

    no_ascii = "é".encode("latin-1") * 8  # HTTP obs-text: Starlette reads it as latin-1
    respuesta = client.post(URL, content=cuerpo, headers={"X-Webhook-Hmac": no_ascii})

    assert respuesta.status_code == 401
    assert _mensajes(sesiones) == []


def test_a_signed_event_with_a_timestamp_no_clock_gives_is_401(client, sesiones) -> None:
    for marca in ("NaN", "1e30"):
        cuerpo = _evento("message", _entrante()).replace(
            f'"timestamp": {int(AHORA.timestamp() * 1000)}'.encode(), f'"timestamp": {marca}'.encode()
        )
        assert marca.encode() in cuerpo

        assert _post(client, cuerpo).status_code == 401
    assert _mensajes(sesiones) == []


def test_a_body_over_the_limit_is_413_before_its_signature_is_checked(client, sesiones) -> None:
    from app.routers.whatsapp_webhook import MAX_CUERPO

    grande = b"x" * (MAX_CUERPO + 1)

    assert _post(client, grande, firma=None).status_code == 413
    assert _mensajes(sesiones) == []


def test_a_body_over_the_limit_without_content_length_is_413(client, sesiones) -> None:
    """Sent in chunks (no Content-Length, or one that lies): the route stops counting past the cap, signed or not."""
    from app.routers.whatsapp_webhook import MAX_CUERPO

    trozo = b"x" * 65_536
    trozos = -(-(MAX_CUERPO + 1) // len(trozo))  # enough chunks to go one byte past the cap

    respuesta = client.post(URL, content=iter([trozo] * trozos), headers={"X-Webhook-Hmac": "00" * 64})

    assert "content-length" not in {k.lower() for k in respuesta.request.headers}
    assert respuesta.status_code == 413
    assert _mensajes(sesiones) == []


def test_an_event_signed_more_than_10_minutes_ago_is_401(client, sesiones) -> None:
    viejo = _evento("message.any", _entrante(), cuando=AHORA - timedelta(minutes=11))

    assert _post(client, viejo).status_code == 401
    assert _mensajes(sesiones) == []


def test_an_event_dated_more_than_10_minutes_ahead_is_401(client, sesiones) -> None:
    """A timestamp in the future is a clock gone wrong or a forged replay window: refused like an old one."""
    adelantado = _evento("message.any", _entrante(), cuando=AHORA + timedelta(minutes=11))
    al_limite = _evento("message.any", _entrante("IN2"), cuando=AHORA + timedelta(minutes=9))

    assert _post(client, adelantado).status_code == 401
    assert _mensajes(sesiones) == []
    assert _post(client, al_limite).status_code == 200
    assert [waha_id for waha_id, _, _ in _mensajes(sesiones)] == [f"false_{p.CUSTOMER_LID}_IN2"]


# --- storing ---------------------------------------------------------------------------------------------------------


def test_a_message_is_stored_after_a_200_under_the_customers_phone(client, sesiones, waha) -> None:
    response = _post(client, _evento("message.any", _entrante(ack=1)))

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert _mensajes(sesiones) == [(f"false_{p.CUSTOMER_LID}_IN1", 1, False)]
    with sesiones() as db:
        chat = db.query(WhatsappChat).one()
        phone = db.query(WhatsappPhone).one()
        # The `@lid` is resolved to the phone, as the poller does: one chat per customer, whichever path stored it.
        assert (chat.chat_key, chat.peer_phone) == (p.CUSTOMER_PHONE, p.CUSTOMER_PHONE)
        assert phone.webhook_last_at == AHORA
    assert waha.lids_pedidos == 1


def test_a_familiar_chats_events_are_stored_but_never_stamp_the_line(client, sesiones, waha) -> None:
    """Familiar activity must never be inferable by anyone but the line's owner: a familiar chat's message and its ack
    are stored, but the line's `webhook_last_at` (shown as "webhook in the last 30 min" and the poll mode) stays put."""
    with sesiones() as db:
        phone = db.query(WhatsappPhone).one()
        db.add(WhatsappFamiliar(phone_id=phone.id, numero=p.CUSTOMER_PHONE))
        db.commit()

    assert _post(client, _evento("message.any", _entrante())).status_code == 200
    ack = {"id": f"false_{p.CUSTOMER_LID}_IN1", "ack": 3}
    assert _post(client, _evento("message.ack", ack)).status_code == 200

    assert _mensajes(sesiones) == [(f"false_{p.CUSTOMER_LID}_IN1", 3, False)]
    with sesiones() as db:
        assert db.query(WhatsappPhone).one().webhook_last_at is None


def test_a_familiar_on_one_line_never_mutes_another_line(client, sesiones, waha) -> None:
    """A familiar mark belongs to its line: the same number writing to another line is an ordinary chat there, so that
    line's event is stored and stamps it (#2563), while the line holding the mark stays unstamped."""
    with sesiones() as db:
        otra = WhatsappPhone(session="Vendedor_Otra", label="Otra")
        db.add(otra)
        db.flush()
        db.add(WhatsappFamiliar(phone_id=otra.id, numero=p.CUSTOMER_PHONE))
        db.commit()

    assert _post(client, _evento("message.any", _entrante())).status_code == 200
    ack = {"id": f"false_{p.CUSTOMER_LID}_IN1", "ack": 3}
    assert _post(client, _evento("message.ack", ack)).status_code == 200

    assert _mensajes(sesiones) == [(f"false_{p.CUSTOMER_LID}_IN1", 3, False)]
    with sesiones() as db:
        sellos = {ph.session: ph.webhook_last_at for ph in db.query(WhatsappPhone)}
        assert sellos == {SESION: AHORA, "Vendedor_Otra": None}


def test_a_repeated_event_stores_one_row(client, sesiones) -> None:
    cuerpo = _evento("message.any", _entrante(ack=1))

    assert _post(client, cuerpo).status_code == 200
    assert _post(client, cuerpo).status_code == 200  # WAHA's retry
    # `message` (inbound) and `message.any` (every message) both carry an inbound message: still one row.
    assert _post(client, _evento("message", _entrante(ack=1))).status_code == 200

    assert _mensajes(sesiones) == [(f"false_{p.CUSTOMER_LID}_IN1", 1, False)]


def test_a_message_the_poller_already_stored_is_not_stored_again(client, sesiones) -> None:
    from app.services.whatsapp.messages import map_message
    from app.services.whatsapp.reconcile import store_messages

    with sesiones() as db:
        phone_id = db.query(WhatsappPhone.id).scalar()
        leido = map_message(_entrante(), {p.CUSTOMER_LID: p.CUSTOMER_PHONE})
        assert store_messages(db, phone_id, [leido]) == 1
        db.commit()

    assert _post(client, _evento("message.any", _entrante())).status_code == 200
    assert len(_mensajes(sesiones)) == 1


def test_an_unknown_session_is_answered_200_and_stores_nothing(client, sesiones) -> None:
    response = _post(client, _evento("message.any", _entrante(), session="Otra_Sesion"))

    assert response.status_code == 200
    assert _mensajes(sesiones) == []


def test_other_events_are_answered_200_and_ignored(client, sesiones) -> None:
    response = _post(client, _evento("session.status", {"status": "WORKING"}))

    assert response.status_code == 200
    assert _mensajes(sesiones) == []


def test_an_ack_raises_the_stored_ack_and_never_lowers_it(client, sesiones) -> None:
    waha_id = f"true_{p.CUSTOMER_LID}_OUT1"
    assert _post(client, _evento("message.any", _entrante("OUT1", from_me=True, ack=1))).status_code == 200

    def ack(valor: int) -> None:
        payload = {"id": waha_id, "from": p.CUSTOMER_LID, "participant": None, "fromMe": True, "ack": valor}
        assert _post(client, _evento("message.ack", payload)).status_code == 200

    ack(3)
    assert _mensajes(sesiones) == [(waha_id, 3, True)]
    ack(2)  # a late DEVICE after READ
    assert _mensajes(sesiones) == [(waha_id, 3, True)]


def test_an_ack_for_a_message_not_stored_yet_stores_nothing(client, sesiones, monkeypatch) -> None:
    from app.routers import whatsapp_webhook

    monkeypatch.setattr(whatsapp_webhook, "ACK_RETRY_SECONDS", 0)
    payload = {"id": f"true_{p.CUSTOMER_LID}_NADA", "from": p.CUSTOMER_LID, "fromMe": True, "ack": 3}

    assert _post(client, _evento("message.ack", payload)).status_code == 200
    assert _mensajes(sesiones) == []


# --- sends from Pricing (whatsapp_envios) ----------------------------------------------------------------------------

CHAT_JID = f"{p.CUSTOMER_PHONE}@c.us"


def _envio(sesiones, *, texto: str, estado: str, waha_id: Optional[str] = None, hace=timedelta(seconds=20)) -> int:
    with sesiones() as db:
        phone_id = db.query(WhatsappPhone.id).scalar()
        chat = WhatsappChat(
            phone_id=phone_id, chat_key=p.CUSTOMER_PHONE, jid=CHAT_JID, peer_phone=p.CUSTOMER_PHONE, is_group=False
        )
        db.add(chat)
        db.flush()
        envio = WhatsappEnvio(
            client_id=f"c-{uuid.uuid4().hex[:8]}",
            chat_id=chat.id,
            usuario_id=1,
            texto=texto,
            estado=estado,
            waha_id=waha_id,
            created_at=AHORA - hace,
        )
        db.add(envio)
        db.commit()
        return envio.id


def _enviado(msg_id: str, texto: str) -> dict[str, Any]:
    mensaje = p.message(msg_id, chat=CHAT_JID, from_me=True, ts=TS, ack=1)
    mensaje["body"] = texto
    return mensaje


def _estado_envio(sesiones, envio_id: int) -> tuple[str, Optional[str], Optional[str]]:
    with sesiones() as db:
        envio = db.get(WhatsappEnvio, envio_id)
        mensaje = db.get(WhatsappMessage, envio.mensaje_id) if envio.mensaje_id else None
        return envio.estado, envio.waha_id, mensaje.waha_id if mensaje else None


def test_the_message_of_an_uncertain_send_links_it_and_marks_it_sent(client, sesiones) -> None:
    """A send WAHA never answered (`incierto`: it may have gone out) is resolved by the message WAHA reports."""
    envio_id = _envio(sesiones, texto="Hola, te paso el precio", estado="incierto")
    waha_id = f"true_{CHAT_JID}_ENV1"

    assert _post(client, _evento("message.any", _enviado("ENV1", "Hola, te paso el precio"))).status_code == 200

    assert _estado_envio(sesiones, envio_id) == ("enviado", waha_id, waha_id)


def test_the_message_of_a_sent_send_not_yet_linked_is_linked_by_its_id(client, sesiones) -> None:
    waha_id = f"true_{CHAT_JID}_ENV2"
    envio_id = _envio(sesiones, texto="Listo", estado="enviado", waha_id=waha_id)

    assert _post(client, _evento("message.any", _enviado("ENV2", "Listo"))).status_code == 200

    assert _estado_envio(sesiones, envio_id) == ("enviado", waha_id, waha_id)


def test_a_message_typed_on_the_phone_links_no_send(client, sesiones) -> None:
    """Another text, or the same text long after the send, is not that send's message."""
    otro_texto = _envio(sesiones, texto="Hola, te paso el precio", estado="incierto")
    assert _post(client, _evento("message.any", _enviado("TEL1", "Otro mensaje"))).status_code == 200
    assert _estado_envio(sesiones, otro_texto) == ("incierto", None, None)


def _segundo_envio(sesiones, primero: int, *, texto: str, hace: timedelta) -> int:
    with sesiones() as db:  # another send in the first one's chat
        segundo = WhatsappEnvio(
            client_id=f"c-{uuid.uuid4().hex[:8]}",
            chat_id=db.get(WhatsappEnvio, primero).chat_id,
            usuario_id=1,
            texto=texto,
            estado="incierto",
            created_at=AHORA - hace,
        )
        db.add(segundo)
        db.commit()
        return segundo.id


def test_two_uncertain_sends_with_the_same_text_link_nothing(client, sesiones) -> None:
    """Which of two equal sends a message belongs to cannot be told: a wrong link is worse than none."""
    primero = _envio(sesiones, texto="Gracias!", estado="incierto", hace=timedelta(seconds=50))
    segundo = _segundo_envio(sesiones, primero, texto="Gracias!", hace=timedelta(seconds=10))

    assert _post(client, _evento("message.any", _enviado("G1", "Gracias!"))).status_code == 200
    assert _post(client, _evento("message.any", _enviado("G2", "Gracias!"))).status_code == 200

    assert _estado_envio(sesiones, primero) == ("incierto", None, None)
    assert _estado_envio(sesiones, segundo) == ("incierto", None, None)
    assert len(_mensajes(sesiones)) == 2  # both messages are still stored


def test_one_uncertain_send_and_another_stored_message_with_its_text_link_nothing(client, sesiones) -> None:
    """The same text typed again on the phone, already stored: which one the send was cannot be told."""
    envio_id = _envio(sesiones, texto="Gracias!", estado="incierto", hace=timedelta(seconds=30))
    with sesiones() as db:
        envio = db.get(WhatsappEnvio, envio_id)
        db.add(
            WhatsappMessage(
                waha_id=f"true_{CHAT_JID}_TEL1",
                phone_id=db.query(WhatsappPhone.id).scalar(),
                chat_id=envio.chat_id,
                from_me=True,
                ts=AHORA - timedelta(seconds=5),
                body="Gracias!",
            )
        )
        db.commit()

    assert _post(client, _evento("message.any", _enviado("G1", "Gracias!"))).status_code == 200

    assert _estado_envio(sesiones, envio_id) == ("incierto", None, None)


def test_a_resend_still_running_keeps_the_older_uncertain_send_unlinked(client, sesiones) -> None:
    """The user sends again after an uncertain send; WAHA reports the new message before the new send has WAHA's
    answer. That message is the resend's (its answer links it), never the uncertain one's."""
    viejo = _envio(sesiones, texto="ok", estado="incierto", hace=timedelta(seconds=60))
    nuevo = _segundo_envio(sesiones, viejo, texto="ok", hace=timedelta(seconds=1))
    with sesiones() as db:  # running: the send was touched just now, by the database's clock
        db.execute(
            text("UPDATE whatsapp_envios SET estado = 'pendiente', updated_at = now() WHERE id = :i"), {"i": nuevo}
        )
        db.commit()

    assert _post(client, _evento("message.any", _enviado("R1", "ok"))).status_code == 200

    assert _estado_envio(sesiones, viejo) == ("incierto", None, None)
    assert _estado_envio(sesiones, nuevo) == ("pendiente", None, None)


def test_an_equal_send_of_another_text_does_not_stop_a_unique_match(client, sesiones) -> None:
    primero = _envio(sesiones, texto="Gracias!", estado="incierto", hace=timedelta(seconds=50))
    otro = _segundo_envio(sesiones, primero, texto="Te paso el precio", hace=timedelta(seconds=10))

    assert _post(client, _evento("message.any", _enviado("G1", "Gracias!"))).status_code == 200

    assert _estado_envio(sesiones, primero) == ("enviado", f"true_{CHAT_JID}_G1", f"true_{CHAT_JID}_G1")
    assert _estado_envio(sesiones, otro) == ("incierto", None, None)


def test_the_same_text_3_minutes_after_the_send_links_nothing(client, sesiones) -> None:
    envio_id = _envio(sesiones, texto="Hola", estado="incierto", hace=timedelta(minutes=3))

    assert _post(client, _evento("message.any", _enviado("TEL3", "Hola"))).status_code == 200

    assert _estado_envio(sesiones, envio_id) == ("incierto", None, None)


def test_the_same_text_long_after_the_send_links_nothing(client, sesiones) -> None:
    viejo = _envio(sesiones, texto="Hola", estado="incierto", hace=timedelta(hours=2))

    assert _post(client, _evento("message.any", _enviado("TEL2", "Hola"))).status_code == 200

    assert _estado_envio(sesiones, viejo) == ("incierto", None, None)


def test_a_send_another_process_holds_is_skipped_never_waited_for_and_linked_later(client, sesiones, waha) -> None:
    """The poll (or another webhook) holds the send's row: the webhook stores the message without waiting for the
    lock (`SKIP LOCKED`) and leaves the link to whoever holds it; the next read of the message links it."""

    @contextmanager
    def sin_esperas():  # a webhook that waited on the lock would fail here instead of hanging the test
        with sesiones() as db:
            db.execute(text("SET lock_timeout = '2s'"))
            yield db

    app.dependency_overrides[get_ingesta] = lambda: Ingesta(
        session_factory=sin_esperas, client_factory=lambda: waha, now=lambda: AHORA
    )
    envio_id = _envio(sesiones, texto="Hola, te paso el precio", estado="incierto")
    evento = _evento("message.any", _enviado("ENV1", "Hola, te paso el precio"))
    waha_id = f"true_{CHAT_JID}_ENV1"

    with sesiones() as otro:
        otro.query(WhatsappEnvio).filter(WhatsappEnvio.id == envio_id).with_for_update().one()

        assert _post(client, evento).status_code == 200

        assert [m for m, _, _ in _mensajes(sesiones)] == [waha_id]  # stored, not waited for
        assert _estado_envio(sesiones, envio_id) == ("incierto", None, None)  # left to the holder
        otro.rollback()

    assert _post(client, evento).status_code == 200  # WAHA's retry, or the poll reading it again
    assert _estado_envio(sesiones, envio_id) == ("enviado", waha_id, waha_id)


# --- live: who is told, and when it was delivered and read (whatsapp-chat-en-vivo) -----------------------------------


@pytest.fixture()
def cambios(monkeypatch) -> list[dict[int, dict[int, bool]]]:
    """What each event publishes to the open inboxes: `{chat_id: {message_id: is new}}`."""
    from app.services.whatsapp import webhook

    publicados: list[dict[int, dict[int, bool]]] = []
    monkeypatch.setattr(webhook, "publish_changes", lambda _db, c: publicados.append(c.by_chat) if c else None)
    return publicados


def _ack(client, valor: int, *, minuto: int, msg_id: str = "OUT1", propio: Optional[str] = None) -> None:
    payload = {"id": f"true_{p.CUSTOMER_LID}_{msg_id}", "from": p.CUSTOMER_LID, "fromMe": True, "ack": valor}
    if propio:
        payload["_data"] = {"Timestamp": propio}
    cuando = AHORA + timedelta(minutes=minuto)
    assert _post(client, _evento("message.ack", payload, cuando=cuando)).status_code == 200


def _horas(sesiones) -> tuple[Optional[datetime], Optional[datetime]]:
    with sesiones() as db:
        m = db.query(WhatsappMessage).one()
        return m.delivered_at, m.read_at


def _min(minuto: int) -> datetime:
    return AHORA + timedelta(minutes=minuto)


@pytest.fixture()
def saliente(client) -> None:
    assert _post(client, _evento("message.any", _entrante("OUT1", from_me=True, ack=1))).status_code == 200


def test_a_new_message_and_each_raised_ack_are_told_and_a_repeat_is_not(client, sesiones, cambios) -> None:
    evento = _evento("message.any", _entrante("OUT1", from_me=True, ack=1))
    _post(client, evento)
    _post(client, evento)
    with sesiones() as db:
        m = db.query(WhatsappMessage).one()
        clave = (m.chat_id, m.id)
    assert cambios == [{clave[0]: {clave[1]: True}}]
    _ack(client, 3, minuto=1)
    _ack(client, 3, minuto=2)
    assert cambios[1:] == [{clave[0]: {clave[1]: False}}]


def test_the_first_delivery_and_read_times_are_kept(client, sesiones, saliente) -> None:
    _ack(client, 2, minuto=1)
    _ack(client, 3, minuto=2)
    _ack(client, 2, minuto=3)
    _ack(client, 3, minuto=4)
    assert _horas(sesiones) == (_min(1), _min(2))


def test_a_read_without_a_delivery_leaves_the_delivery_empty(client, sesiones, saliente) -> None:
    _ack(client, 3, minuto=2)
    assert _horas(sesiones) == (None, _min(2))
    _ack(client, 2, minuto=4)  # another device of the customer, after the read: not when it was delivered
    assert _horas(sesiones) == (None, _min(2))
    _ack(client, 2, minuto=1)  # the real delivery, arrived late
    assert _horas(sesiones) == (_min(1), _min(2))


def test_a_played_audio_does_not_invent_a_read_time(client, sesiones, saliente) -> None:
    _ack(client, 4, minuto=2)
    assert _horas(sesiones) == (None, None)


def test_the_receipts_own_time_wins_over_the_events(client, sesiones, saliente) -> None:
    propio = (_min(1)).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
    _ack(client, 3, minuto=3, propio=propio)
    assert _horas(sesiones)[1] == _min(1).replace(microsecond=123456)


def test_a_receipt_time_no_receipt_can_have_is_not_used(client, sesiones, saliente) -> None:
    _ack(client, 3, minuto=3, propio="0001-01-01T00:00:00Z")
    assert _horas(sesiones)[1] == _min(3)


@pytest.mark.parametrize("ya", [2, 3])
def test_a_repeated_tick_never_dates_a_message_whose_time_is_not_known(
    client, sesiones, saliente, cambios, ya: int
) -> None:
    """Delivered or read before the deploy, or raised by the poll: another device confirming it the next morning is not
    when it happened, so the state stays without a time."""
    with sesiones() as db:
        db.query(WhatsappMessage).update({"ack": ya})
        db.commit()
    cambios.clear()
    _ack(client, ya, minuto=5)
    _ack(client, 2, minuto=6)
    assert _horas(sesiones) == (None, None)
    assert cambios == []


def test_a_message_delivered_without_a_known_time_still_gets_its_read_time(client, sesiones, saliente) -> None:
    with sesiones() as db:
        db.query(WhatsappMessage).update({"ack": 2})
        db.commit()
    _ack(client, 3, minuto=2)
    assert _horas(sesiones) == (None, _min(2))


def test_an_ack_that_wins_the_race_with_its_message_is_tried_again(client, sesiones, monkeypatch) -> None:
    from app.routers import whatsapp_webhook

    async def llega_el_mensaje(_segundos: float) -> None:
        from app.services.whatsapp.messages import map_message
        from app.services.whatsapp.reconcile import store_messages

        with sesiones() as db:
            crudo = _entrante("OUT1", from_me=True, ack=1)
            phone_id = db.query(WhatsappPhone.id).scalar()
            store_messages(db, phone_id, [map_message(crudo, {p.CUSTOMER_LID: p.CUSTOMER_PHONE})])
            db.commit()

    monkeypatch.setattr(whatsapp_webhook, "_pause", llega_el_mensaje)
    _ack(client, 2, minuto=1)
    assert _mensajes(sesiones) == [(f"true_{p.CUSTOMER_LID}_OUT1", 2, True)]
    assert _horas(sesiones)[0] == _min(1)


@pytest.mark.parametrize("me", [AJENO, None])
def test_nothing_of_another_phone_is_stored(client, sesiones, me) -> None:
    """Whoever scans the QR gets linked in WAHA: with another number, or none said, the event leaves no trace."""
    assert _post(client, _evento("message.any", _entrante(), me=me)).status_code == 200
    with sesiones() as db:
        assert db.query(WhatsappMessage).count() == 0 and db.query(WhatsappChat).count() == 0
        assert db.query(WhatsappPhone).one().webhook_last_at is None


def test_a_line_read_until_now_takes_its_phones_number_and_a_down_one_does_not(client, sesiones) -> None:
    with sesiones() as db:
        phone = db.query(WhatsappPhone).one()
        phone.numero, phone.last_reconciled_at = None, AHORA - timedelta(days=3)
        db.commit()
    _post(client, _evento("message.any", _entrante()))
    assert _mensajes(sesiones) == []
    with sesiones() as db:
        db.query(WhatsappPhone).one().last_reconciled_at = AHORA - timedelta(minutes=20)
        db.commit()
    _post(client, _evento("message.any", _entrante()))
    assert len(_mensajes(sesiones)) == 1
    with sesiones() as db:
        assert db.query(WhatsappPhone).one().numero == PROPIO


# --- edits: made on the phone, by the customer, or our own coming back (owner 28/12) --------------------------------


def _editado(msg_id: str, texto: str, *, minuto: int, from_me: bool = True, **kwargs: Any) -> bytes:
    """WAHA GOWS's `message.edited`: a message of its own, with its own id and time, that names the edited one by
    WhatsApp's bare id (shape from WAHA's source, `session.gows.core.ts`)."""
    crudo = p.message(f"EDICION{minuto}", from_me=from_me, ts=TS + minuto * 60, **kwargs)
    return _evento(
        "message.edited", {**crudo, "body": texto, "editedMessageId": msg_id}, cuando=AHORA + timedelta(minutes=minuto)
    )


def _texto(sesiones) -> tuple[str, Optional[datetime], Optional[list[str]]]:
    with sesiones() as db:
        m = db.query(WhatsappMessage).one()
        return m.body, m.edited_at, m.edit_history and [h["texto"] for h in m.edit_history]


@pytest.mark.parametrize("from_me", [True, False])
def test_an_edit_replaces_the_text_and_keeps_the_one_it_had(client, sesiones, cambios, from_me) -> None:
    _post(client, _evento("message.any", _entrante("M1", from_me=from_me)))
    cambios.clear()
    assert _post(client, _editado("M1", "corregido", minuto=3, from_me=from_me)).status_code == 200
    assert _texto(sesiones) == ("corregido", _min(3), ["x" * 12])
    assert [list(c.values()) for c in cambios] == [[{1: True}]]  # the chat list shows it too
    _post(client, _editado("M1", "corregido", minuto=3, from_me=from_me))  # WAHA's retry, or our own edit coming back
    assert _texto(sesiones) == ("corregido", _min(3), ["x" * 12])
    assert len(cambios) == 1


def test_an_older_edit_that_arrives_late_does_not_come_back(client, sesiones, saliente) -> None:
    _post(client, _editado("OUT1", "segunda", minuto=5))
    _post(client, _editado("OUT1", "primera", minuto=2))
    assert _texto(sesiones) == ("segunda", _min(5), ["x" * 12])


def test_an_edit_back_to_the_stored_text_that_arrives_first_still_wins(client, sesiones, saliente) -> None:
    _post(client, _editado("OUT1", "x" * 12, minuto=5))
    _post(client, _editado("OUT1", "en el medio", minuto=2))
    assert _texto(sesiones) == ("x" * 12, _min(5), None)


def test_a_customer_never_edits_our_message(client, sesiones, saliente) -> None:
    _post(client, _editado("OUT1", "trampa", minuto=1, from_me=False))
    assert _texto(sesiones)[0] == "x" * 12


def test_an_edit_without_text_or_target_changes_nothing(client, sesiones, saliente) -> None:
    _post(client, _editado("OUT1", "", minuto=1))
    _post(client, _editado("", "algo", minuto=1))
    assert _texto(sesiones) == ("x" * 12, None, None)


def test_an_edit_of_a_group_message_finds_it_by_its_sender(client, sesiones) -> None:
    grupo, quien = "120363000000000001@g.us", "5491100000333@c.us"
    _post(client, _evento("message.any", p.message("G1", chat=grupo, participant=quien, ts=TS)))
    _post(client, _editado("G1", "corregido", minuto=1, from_me=False, chat=grupo, participant=quien))
    assert _texto(sesiones)[0] == "corregido"


def test_a_familiar_chats_edit_never_stamps_the_line(client, sesiones, saliente) -> None:
    with sesiones() as db:
        phone = db.query(WhatsappPhone).one()
        phone.webhook_last_at = None
        db.add(WhatsappFamiliar(phone_id=phone.id, numero=p.CUSTOMER_PHONE))
        db.commit()
    _post(client, _editado("OUT1", "corregido", minuto=1))
    assert _texto(sesiones)[0] == "corregido"
    with sesiones() as db:
        assert db.query(WhatsappPhone).one().webhook_last_at is None


def test_an_edit_from_another_phone_changes_nothing(client, sesiones, saliente) -> None:
    evento = json.loads(_editado("OUT1", "ajeno", minuto=1))
    evento["me"] = {"id": f"{AJENO}@c.us"}
    _post(client, json.dumps(evento).encode())
    assert _texto(sesiones)[0] == "x" * 12


TELEFONO = f"{p.CUSTOMER_PHONE}@c.us"


@pytest.mark.parametrize("guardado,avisado", [(TELEFONO, p.CUSTOMER_LID), (p.CUSTOMER_LID, TELEFONO)])
@pytest.mark.parametrize("from_me", [True, False])
def test_an_edit_told_under_the_chats_other_address_finds_its_message(
    client, sesiones, guardado, avisado, from_me
) -> None:
    """WhatsApp names a chat by its phone or by its LID: some of our sends are stored under one and told under the
    other (menu's review R1)."""
    _post(client, _evento("message.any", _entrante("M_1", from_me=from_me, chat=guardado)))
    _post(client, _editado("M_1", "corregido", minuto=3, from_me=from_me, chat=avisado))
    assert _texto(sesiones) == ("corregido", _min(3), ["x" * 12])


def test_the_other_address_never_reaches_another_message(client, sesiones, monkeypatch) -> None:
    """Not another author's, another line's, an id that only ends or looks the same, an old one, nor one of two."""
    from app.routers import whatsapp_webhook

    async def sin_espera(_segundos: float) -> None: ...

    monkeypatch.setattr(whatsapp_webhook, "_pause", sin_espera)
    with sesiones() as db:
        db.add(WhatsappPhone(session="Otra", label="Otra", numero=AJENO))
        db.commit()
    otro = f"{p.OTHER_PHONE}@c.us"
    for crudo, linea in [
        (p.message("M_1", chat=TELEFONO, from_me=False, ts=TS), {}),
        (p.message("M_1", chat=TELEFONO, from_me=True, ts=TS), {"session": "Otra", "me": AJENO}),
        (p.message("XM_1", chat=TELEFONO, from_me=True, ts=TS), {}),
        (p.message("Mx1", chat=TELEFONO, from_me=True, ts=TS), {}),
        (p.message("VIEJO", chat=TELEFONO, from_me=True, ts=TS - 2 * 86400), {}),
        (p.message("DOS", chat=TELEFONO, from_me=True, ts=TS), {}),
        (p.message("DOS", chat=otro, from_me=True, ts=TS), {}),
    ]:
        _post(client, _evento("message.any", crudo, **linea))
    for msg_id in ("M_1", "VIEJO", "DOS"):
        _post(client, _editado(msg_id, "corregido", minuto=3))
    with sesiones() as db:
        assert db.query(WhatsappMessage).count() == 7
        assert {m.body for m in db.query(WhatsappMessage)} == {"x" * 12}


def test_a_familiar_chats_edit_under_its_other_address_never_stamps_the_line(client, sesiones) -> None:
    _post(client, _evento("message.any", _entrante("M1", from_me=True, chat=TELEFONO)))
    with sesiones() as db:
        phone = db.query(WhatsappPhone).one()
        phone.webhook_last_at = None
        db.add(WhatsappFamiliar(phone_id=phone.id, numero=p.CUSTOMER_PHONE))
        db.commit()
    _post(client, _editado("M1", "corregido", minuto=1))
    assert _texto(sesiones)[0] == "corregido"
    with sesiones() as db:
        assert db.query(WhatsappPhone).one().webhook_last_at is None
