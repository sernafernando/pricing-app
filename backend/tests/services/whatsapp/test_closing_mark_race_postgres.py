"""menu on #2987: a customer message saved at the very moment of the mark must never stay closed unseen. Two real
Postgres connections: one stores the message as the webhook and the poll do, the other marks the chat. Invented data."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Iterator

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.auditoria import Auditoria
from app.models.crm_clasificacion import CrmClasificacion
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from app.services import crm_clasificaciones, whatsapp_bandeja
from app.services.crm_actividad import ActividadError
from app.services.whatsapp.messages import MappedMessage
from app.services.whatsapp.reconcile import store_messages
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    Auditoria.__table__,
    CrmClasificacion.__table__,
]
KEY = "5491100000001"


@pytest.fixture()
def sessions() -> Iterator[sessionmaker]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_race_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    # A lock never released fails the test instead of hanging it.
    engine = create_engine(
        POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema} -cstatement_timeout=20000"}
    )
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios (id) VALUES (1)"))
            conn.execute(text("CREATE TABLE anura_llamadas (id BIGINT PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE mail_mensajes (id BIGINT PRIMARY KEY)"))
            for table in _TABLES:
                table.create(bind=conn)
        factory = sessionmaker(bind=engine)
        with factory() as db:
            db.add(WhatsappPhone(id=1, session="Demo", label="Demo"))
            db.flush()
            store_messages(db, 1, [_message("seen", datetime.now(UTC) - timedelta(minutes=1))])
            db.commit()
        yield factory
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _message(waha_id: str, ts: datetime) -> MappedMessage:
    return MappedMessage(
        waha_id=waha_id,
        chat_jid=f"{KEY}@c.us",
        chat_key=KEY,
        peer_phone=KEY,
        is_group=False,
        from_me=False,
        sender_jid=None,
        ts=ts,
        kind="chat",
        body="Una cosa más",
        reply_to_waha_id=None,
        ack=None,
        has_media=False,
        media_mimetype=None,
        media_size=None,
    )


def _mark(sessions: sessionmaker, ready=lambda pid: None) -> str:
    """What the inbox does with "Listo": it reads the chat, then marks it with the last message it showed."""
    with sessions() as db:
        chat = db.scalars(select(WhatsappChat)).one()
        seen = db.scalar(select(WhatsappMessage.id).where(WhatsappMessage.waha_id == "seen"))
        ready(db.scalar(text("SELECT pg_backend_pid()")))
        try:
            crm_clasificaciones.marcar_cierre(db, chat, 1, "no_correspondia", ultimo_visto=seen)
        except ActividadError as error:
            return str(error.status)
        return "marked"


def _closed(db: Session) -> bool:
    cierre = whatsapp_bandeja._cierre_vigente().correlate(WhatsappChat).scalar_subquery()
    return db.scalar(select(cierre).select_from(WhatsappChat)) is not None


def test_a_message_whose_transaction_began_before_the_mark_reopens_the_chat(sessions):
    with sessions() as storing:
        storing.scalar(text("SELECT now()"))  # the webhook's transaction is open: its now() is before the mark
        written = datetime.now(UTC)
        assert _mark(sessions) == "marked"
        with sessions() as db:
            assert _closed(db)
        store_messages(storing, 1, [_message("same moment", written)])
        storing.commit()
    with sessions() as db:
        assert not _closed(db)


def test_a_message_being_saved_is_waited_for_and_refuses_the_mark(sessions):
    pids: list[int] = []
    with sessions() as storing, sessions() as watching, ThreadPoolExecutor(1) as pool:
        store_messages(storing, 1, [_message("in flight", datetime.now(UTC))])
        marking = pool.submit(_mark, sessions, pids.append)
        waits = text("SELECT cardinality(pg_blocking_pids(:pid)) > 0")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not marking.done():
            if pids and watching.scalar(waits, {"pid": pids[0]}):
                break
            time.sleep(0.02)
        storing.commit()
        assert marking.result(timeout=15) == "409"
    with sessions() as db:
        assert not _closed(db)
        assert db.scalars(select(CrmClasificacion)).all() == []
