"""The automatic "Listo" from the message WAHA tells to the mark, on Postgres (whatsapp-listo-automatico-tarea.md): it
is there before the open inboxes are told, a failure never loses the message, and a message that arrives while the
chat is being marked is not hidden behind the mark. Invented numbers and texts."""

from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.constants import SYSTEM_USERNAME
from app.models.auditoria import Auditoria
from app.models.crm_clasificacion import CrmClasificacion
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from app.services import whatsapp_bandeja as inbox
from app.services.whatsapp import auto_done, reconcile, webhook
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types
from tests.services.whatsapp import waha_payloads as p

pytestmark = pytest.mark.postgres

LINE = "5491100000860"
CHAT = f"{p.CUSTOMER_PHONE}@c.us"
# The real clock: the database stamps the stored messages and the mark with its own.
NOW = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
TABLES = [
    "whatsapp_phones",
    "whatsapp_chats",
    "whatsapp_messages",
    "whatsapp_envios",
    "whatsapp_familiares",
    "whatsapp_numeros_internos",
    "tb_customer",
    "clientes_vendedor",
    "crm_clasificaciones",
    "auditoria",
]


@pytest.fixture()
def sessions() -> Iterator[Any]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    from app.core.database import Base
    from app.models.cliente_contacto import ClienteVendedor

    names = [ClienteVendedor.__tablename__ if n == "clientes_vendedor" else n for n in TABLES]
    tables = [Base.metadata.tables[n] for n in names]
    users = Base.metadata.tables["usuarios"]
    _restore_pristine_pg_types([*tables, users])
    schema = f"wa_auto_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    factory = sessionmaker(bind=engine)

    @contextmanager
    def session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    try:
        with engine.begin() as conn:
            # Only what the mark reads of these tables: every column of `usuarios`, as plain text.
            columns = ", ".join(f'"{c.name}" TEXT' for c in users.columns if c.name != "id")
            conn.execute(text(f"CREATE TABLE usuarios (id SERIAL PRIMARY KEY, {columns})"))
            conn.execute(text("INSERT INTO usuarios (username) VALUES (:u)"), {"u": SYSTEM_USERNAME})
            for other in ("anura_llamadas", "mail_mensajes"):
                conn.execute(text(f"CREATE TABLE {other} (id BIGINT PRIMARY KEY)"))
            for table in tables:
                table.create(bind=conn)
        with session() as db:
            db.add(WhatsappPhone(session="Ventas_General", label="General", numero=LINE))
            db.commit()
        yield session
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _raw(msg_id: str, body: str | None, seconds: int, *, from_me=False, kind="conversation") -> dict[str, Any]:
    media = {"mimetype": "image/webp", "file_length": 100} if kind == "stickerMessage" else {}
    ts = int(NOW.timestamp()) + seconds
    return {**p.message(msg_id, chat=CHAT, from_me=from_me, ts=ts, kind=kind, ack=1, **media), "body": body}


def _tell(sessions, payload: dict[str, Any], event: str = "message.any") -> str:
    envelope = {"event": event, "session": "Ventas_General", "me": {"id": f"{LINE}@c.us"}, "payload": payload}
    return webhook.procesar_evento(sessions, lambda: None, envelope, NOW + timedelta(minutes=1))


def _marks(sessions) -> list[str]:
    with sessions() as db:
        return [k.tipo for k in db.query(CrmClasificacion)]


def _shown(sessions) -> str | None:
    """The mark that stands, by the inbox's own rule."""
    with sessions() as db:
        return db.scalar(inbox._cierre_vigente().select_from(CrmClasificacion, WhatsappChat))


@pytest.mark.parametrize("closing", [("¡Muchas gracias!", "conversation"), (None, "stickerMessage")])
def test_the_chat_is_marked_before_the_open_inboxes_are_told(sessions, monkeypatch, closing) -> None:
    seen = []
    monkeypatch.setattr(webhook, "publish_changes", lambda db, changes: seen.append(_marks(sessions)))
    _tell(sessions, _raw("OUT1", "Sale $10", 0, from_me=True))
    assert _tell(sessions, _raw("IN1", closing[0], 5, kind=closing[1])) == "nuevo"
    assert seen == [[], ["no_correspondia"]]
    assert _shown(sessions) == "no_correspondia"  # the message was stored after it was written, and does not reopen it


def test_a_question_that_follows_reopens_it(sessions) -> None:
    _tell(sessions, _raw("OUT1", "Sale $10", 0, from_me=True))
    _tell(sessions, _raw("IN1", "gracias", 5))
    _tell(sessions, _raw("IN2", "¿y el envío?", 6))
    assert _marks(sessions) == []


def test_the_poll_marks_what_the_webhook_missed(sessions) -> None:
    from app.services.whatsapp.waha_client import SesionWaha

    class Waha:
        def session_info(self, session: str) -> SesionWaha:
            return SesionWaha("WORKING", LINE)

        def messages_page(self, session: str, *, since, limit: int, offset: int) -> list[dict]:
            return [_raw("OUT1", "Sale $10", 0, from_me=True), _raw("IN1", "gracias", 5)] if offset == 0 else []

        def lids(self, session: str) -> dict[str, str]:
            return {}

        contacts = lids

    with sessions() as db:
        phone_id = db.query(WhatsappPhone.id).scalar()
    assert reconcile.reconcile_phone(sessions, Waha(), phone_id, now=NOW + timedelta(minutes=30))["inserted"] == 2
    assert _marks(sessions) == ["no_correspondia"]


def test_a_mark_that_fails_never_loses_the_message(sessions, monkeypatch, caplog) -> None:
    told = []
    monkeypatch.setattr(webhook, "publish_changes", lambda db, changes: told.append(changes))
    _tell(sessions, _raw("OUT1", "Sale $10", 0, from_me=True))
    with sessions() as db:
        db.execute(text("DROP TABLE auditoria"))
        db.commit()
    assert _tell(sessions, _raw("IN1", "gracias", 5)) == "nuevo"
    with sessions() as db:
        assert db.query(WhatsappMessage).count() == 2
    assert _marks(sessions) == [] and len(told) == 2
    assert "not reviewed (ProgrammingError)" in caplog.text and "gracias" not in caplog.text


@pytest.mark.parametrize("its_review_fails", [False, True])
def test_a_message_stored_while_the_chat_is_being_marked_is_not_hidden(sessions, monkeypatch, its_review_fails) -> None:
    """The question comes in, in the same second, after the review read the messages and before it marks: it waits for
    the mark, then takes it off. If its own review fails the mark stays, but no longer stands: the chat is pending."""
    _tell(sessions, _raw("OUT1", "Sale $10", 0, from_me=True))
    reading, real = threading.Event(), auto_done._only_closed
    waited: list[bool] = []

    def slow(db, chat) -> bool:
        closed = real(db, chat)
        if not reading.is_set():
            reading.set()
            question.join(1)
            waited.append(question.is_alive())
        return closed

    def ask() -> None:
        assert reading.wait(5)
        if its_review_fails:
            monkeypatch.setattr(webhook.auto_done, "review", lambda *_args, **_kwargs: None)
        _tell(sessions, _raw("IN2", "¿y el envío?", 5))

    question = threading.Thread(target=ask)
    monkeypatch.setattr(auto_done, "_only_closed", slow)
    question.start()
    _tell(sessions, _raw("IN1", "gracias", 5))
    question.join(10)
    assert waited == [True]
    with sessions() as db:
        assert db.query(WhatsappMessage).count() == 3 and db.query(WhatsappChat).count() == 1
        assert db.query(Auditoria).count() == (1 if its_review_fails else 2)  # marked, then taken off
    assert _marks(sessions) == (["no_correspondia"] if its_review_fails else [])
    assert _shown(sessions) is None


@contextmanager
def _class_and_mark(sessions):
    """A chat with a class of Mi día and a mark on one day, as two rows (migration 20270226 allows it)."""
    with sessions() as db:
        db.execute(text("ALTER TABLE crm_clasificaciones DROP CONSTRAINT IF EXISTS uq_crm_clasificaciones_chat_fecha"))
        db.commit()
        yield db
        mark = db.query(CrmClasificacion).filter_by(tipo="no_correspondia").one()
        db.add(
            CrmClasificacion(
                usuario_id=mark.usuario_id,
                fecha=mark.fecha,
                origen="whatsapp",
                whatsapp_chat_id=mark.whatsapp_chat_id,
                tipo="seguimiento",
                clasificado_por=mark.usuario_id,
            )
        )
        db.commit()


def test_a_question_takes_the_mark_off_and_leaves_the_class_next_to_it(sessions) -> None:
    with _class_and_mark(sessions):
        _tell(sessions, _raw("OUT1", "Sale $10", 0, from_me=True))
        _tell(sessions, _raw("IN1", "gracias", 5))
    _tell(sessions, _raw("IN2", "¿y el envío?", 6))
    assert _marks(sessions) == ["seguimiento"]


def test_another_closing_never_marks_a_chat_that_took_a_class(sessions) -> None:
    with _class_and_mark(sessions):
        _tell(sessions, _raw("OUT1", "Sale $10", 0, from_me=True))
        _tell(sessions, _raw("IN1", "gracias", 5))
    _tell(sessions, _raw("IN2", "ok", 20))
    assert sorted(_marks(sessions)) == ["no_correspondia", "seguimiento"]
    assert _shown(sessions) is None
