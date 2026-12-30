"""W1 on Postgres: a message sent from Pricing is stored from WAHA's answer, and the 5-minute reconcile reading the
same message (same `waha_id`) does not store it twice. Invented numbers and names."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.whatsapp.waha_client import SesionWaha
from app.models.auditoria import Auditoria
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappPhone,
)
from app.services.whatsapp import envios
from app.services.whatsapp.messages import map_message
from app.services.whatsapp.reconcile import store_messages
from app.services.whatsapp_accesos import Lector
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappEnvio.__table__,
    Auditoria.__table__,
    WhatsappFamiliar.__table__,
    WhatsappAccesoCliente.__table__,
]
AHORA = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_env_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios (id) VALUES (1)"))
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


class _Sender:
    def __init__(self):
        self.pedidos = []

    def session_info(self, session):
        return SesionWaha("WORKING", "5491100000860")

    def send_text(self, session, chat_id, texto, reply_to=None):
        self.pedidos.append((session, chat_id, texto))
        return {"id": f"true_{chat_id}_ENVIO", "timestamp": int(AHORA.timestamp()), "fromMe": True, "ack": 1}


def test_the_reconcile_does_not_store_the_sent_message_twice(db):
    phone = WhatsappPhone(session="Ventas_Prueba", label="General", numero="5491100000860")
    db.add(phone)
    db.flush()
    chat = WhatsappChat(
        phone_id=phone.id,
        chat_key="5491100000001",
        jid="5491100000001@c.us",
        peer_phone="5491100000001",
        is_group=False,
    )
    db.add(chat)
    db.commit()
    sender = _Sender()
    usuario = SimpleNamespace(id=1, sm_id=None)

    out = envios.enviar_texto(db, usuario, Lector(1, None, True), chat.id, "Hola", "c-pg-0001", sender=sender)
    assert out.estado == "enviado"
    assert sender.pedidos == [("Ventas_Prueba", "5491100000001@c.us", "Hola")]

    # The reconcile then reads the same message from WAHA: same id, a higher ack.
    leido = map_message(
        {
            "id": out.waha_id,
            "timestamp": int(AHORA.timestamp()),
            "_data": {"Info": {"Chat": "5491100000001@c.us"}},
            "fromMe": True,
            "body": "Hola",
            "ack": 3,
        },
        {},
    )
    assert leido is not None and leido.chat_key == chat.chat_key
    assert store_messages(db, phone.id, [leido]) == 0
    db.commit()
    filas = db.query(WhatsappMessage).all()
    assert [(m.waha_id, m.ack, m.body) for m in filas] == [(out.waha_id, 3, "Hola")]


@pytest.mark.parametrize("falla", ["sin_respuesta", "copia"])
def test_an_answer_by_another_line_not_stored_at_once_is_linked_when_that_line_brings_it(db, monkeypatch, falla):
    """A lent chat answered by another line, with no answer from WAHA or with its copy failing to store: the message comes in on that line's chat with
    the same number, and the send (kept on the lent chat) is linked to it, so the lent chat shows it."""
    from app.services.cliente_contacto import ContactoError
    from app.services.whatsapp.waha_client import WahaError
    from app.services.whatsapp_bandeja import lines_left_by

    general = WhatsappPhone(session="Ventas_Prueba", label="General", numero="5491100000860")
    suya = WhatsappPhone(session="Ana_Prueba", label="Ana", numero="5491100000861", sm_id=30)
    db.add_all([general, suya])
    db.flush()
    numero = "5491100000004"
    chat = WhatsappChat(phone_id=suya.id, chat_key=numero, jid=f"{numero}@c.us", peer_phone=numero, is_group=False)
    ahora = datetime.now(UTC)
    db.add_all(
        [
            chat,
            WhatsappAccesoCliente(
                usuario_id=1,
                phone_id=suya.id,
                puede_responder=True,
                responder_phone_id=general.id,
                desde=ahora - timedelta(days=1),
            ),
        ]
    )
    db.commit()

    class _SinRespuesta(_Sender):
        def send_text(self, session, chat_id, texto, reply_to=None):
            super().send_text(session, chat_id, texto, reply_to)
            raise WahaError("sendText", kind="ReadTimeout")

    lector, usuario = Lector(1, None), SimpleNamespace(id=1, sm_id=None)
    if falla == "sin_respuesta":
        sender, waha_id = _SinRespuesta(), f"true_{numero}@c.us_DESPUES"
        with pytest.raises(ContactoError):
            envios.enviar_texto(db, usuario, lector, chat.id, "Hola", "c-pg-0009", sender=sender)
    else:

        def no_guarda(*args, **kwargs):
            raise RuntimeError("no se guardó")

        sender, waha_id = _Sender(), f"true_{numero}@c.us_ENVIO"
        monkeypatch.setattr(envios, "_guardar_mensaje", no_guarda)
        envios.enviar_texto(db, usuario, lector, chat.id, "Hola", "c-pg-0009", sender=sender)
    assert sender.pedidos == [("Ventas_Prueba", f"{numero}@c.us", "Hola")]
    envio = db.query(WhatsappEnvio).one()
    assert (envio.estado, envio.mensaje_id) == ("incierto" if falla == "sin_respuesta" else "enviado", None)

    leido = map_message(
        {
            "id": waha_id,
            "timestamp": int(datetime.now(UTC).timestamp()),
            "_data": {"Info": {"Chat": f"{numero}@c.us"}},
            "fromMe": True,
            "body": "Hola",
            "ack": 2,
        },
        {},
    )
    assert store_messages(db, general.id, [leido]) == 1
    db.commit()
    db.refresh(envio)
    assert (envio.estado, envio.chat_id) == ("enviado", chat.id)
    db.refresh(chat)  # answered: it no longer waits, and its own last message stays as it was
    assert chat.last_outbound_at is not None and chat.last_message_at is None
    assert lines_left_by(db, chat.id) == {envio.mensaje_id: "General"}


def test_two_retries_at_once_claim_an_errored_send_once(db):
    phone = WhatsappPhone(session="Ventas_Prueba", label="General", numero="5491100000860")
    db.add(phone)
    db.flush()
    chat = WhatsappChat(phone_id=phone.id, chat_key="5491100000002", jid="5491100000002@c.us", is_group=False)
    db.add(chat)
    db.flush()
    envio = WhatsappEnvio(client_id="c-pg-0002", chat_id=chat.id, usuario_id=1, texto="Hola", estado="error")
    db.add(envio)
    db.commit()
    # Both requests read the row as `error` before either claims it.
    otra = Session(bind=db.get_bind())
    try:
        copia = otra.get(WhatsappEnvio, envio.id)
        assert (envio.estado, copia.estado) == ("error", "error")
        assert envios._reclamar(db, envio, "Hola") is True
        assert envios._reclamar(otra, copia, "Hola") is False
        assert copia.estado == "pendiente"
    finally:
        otra.close()


def test_two_brand_new_sends_with_the_same_client_id_at_once_send_once(db, monkeypatch):
    import threading

    from app.services.cliente_contacto import ContactoError

    phone = WhatsappPhone(session="Ventas_Prueba", label="General", numero="5491100000860")
    db.add(phone)
    db.flush()
    chat = WhatsappChat(
        phone_id=phone.id,
        chat_key="5491100000003",
        jid="5491100000003@c.us",
        peer_phone="5491100000003",
        is_group=False,
    )
    db.add(chat)
    db.commit()
    chat_id = chat.id
    sender = _Sender()
    barrera = threading.Barrier(2)
    salidas = []
    # Both requests have looked the client_id up (and found nothing) before either inserts: the unique index decides.
    antes_de_insertar = threading.Barrier(2)
    registrar = envios._registrar

    def registrar_a_la_vez(*args, **kwargs):
        antes_de_insertar.wait(timeout=10)
        return registrar(*args, **kwargs)

    monkeypatch.setattr(envios, "_registrar", registrar_a_la_vez)

    def enviar():
        sesion = Session(bind=db.get_bind())
        try:
            barrera.wait()
            r = envios.enviar_texto(
                sesion,
                SimpleNamespace(id=1, sm_id=None),
                Lector(1, None, True),
                chat_id,
                "Hola",
                "c-pg-0003",
                sender=sender,
            )
            salidas.append(("ok", r.estado))
        except ContactoError as error:
            salidas.append((error.status, str(error)))
        except Exception as error:  # noqa: BLE001 - an unhandled error is what this test must rule out
            salidas.append(("boom", type(error).__name__))
        finally:
            sesion.close()

    hilos = [threading.Thread(target=enviar) for _ in range(2)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=30)
    assert sorted(salidas, key=str) == sorted([("ok", "enviado"), (409, "Ese mensaje se está enviando")], key=str)
    assert len(sender.pedidos) == 1
    assert db.query(WhatsappEnvio).count() == 1
