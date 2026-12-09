"""W1 on Postgres: a message sent from Pricing is stored from WAHA's answer, and the 5-minute reconcile reading the
same message (same `waha_id`) does not store it twice. Invented numbers and names."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.auditoria import Auditoria
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone
from app.services.whatsapp import envios
from app.services.whatsapp.messages import map_message
from app.services.whatsapp.reconcile import store_messages
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappEnvio.__table__,
    Auditoria.__table__,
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

    def send_text(self, session, chat_id, texto):
        self.pedidos.append((session, chat_id, texto))
        return {"id": f"true_{chat_id}_ENVIO", "timestamp": int(AHORA.timestamp()), "fromMe": True, "ack": 1}


def test_the_reconcile_does_not_store_the_sent_message_twice(db):
    phone = WhatsappPhone(session="Ventas_Prueba", label="General")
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

    out = envios.enviar_texto(db, usuario, chat.id, "Hola", "c-pg-0001", sender=sender)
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
