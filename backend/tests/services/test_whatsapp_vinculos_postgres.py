"""`services.whatsapp_vinculos` on Postgres (WAHA stage 1 PR3): the effective state (interno from the internal numbers
list, "volvió a escribir" after a discard), both linkers, linking with the phone kept as contact, and a state change
conditioned on what was read. The router tests cover the rules on SQLite; this pins the SQL on the real engine.
Invented numbers and names."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.auditoria import Auditoria
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappNumeroInterno, WhatsappPhone
from app.services import whatsapp_vinculos as wv
from app.services.cliente_contacto import ContactoError
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    TBCustomer.__table__,
    TBSalesman.__table__,
    ClienteContacto.__table__,
    ClienteVendedor.__table__,
    Auditoria.__table__,
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappNumeroInterno.__table__,
    WhatsappFamiliar.__table__,
]
AHORA = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_vinc_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios VALUES (7)"))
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


def _chat(db, phone, peer, name, minutos, **extra):
    chat = WhatsappChat(
        phone_id=phone.id,
        chat_key=peer,
        jid=f"{peer}@c.us",
        peer_phone=peer,
        contact_name=name,
        is_group=False,
        last_message_at=AHORA - timedelta(minutes=minutos),
        last_inbound_at=AHORA - timedelta(minutes=minutos),
        **extra,
    )
    db.add(chat)
    return chat


def test_states_linkers_and_link_on_postgres(db):
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO"))
    phone = WhatsappPhone(session="Ventas_Prueba", label="Ventas prueba")
    db.add(phone)
    db.flush()
    nuevo = _chat(db, phone, "5491100000001", "José Pérez", 1)
    volvio = _chat(
        db, phone, "5491100000002", "Otro", 2, link_status="no_cliente", link_status_at=AHORA - timedelta(hours=1)
    )
    interno = _chat(db, phone, "5491100000003", "Depósito", 3)
    sugerido = _chat(db, phone, "5491100000004", "Ana de Gauss", 4)
    db.add(WhatsappNumeroInterno(phone="5491100000003", label="Depósito"))
    db.commit()

    assert [n.chat_id for n in wv.buscar_numeros(db, None)] == [nuevo.id, volvio.id, sugerido.id]
    assert [n.chat_id for n in wv.buscar_numeros(db, "JOSE")] == [nuevo.id]
    assert [n.chat_id for n in wv.buscar_numeros(db, "11 0000-0002")] == [volvio.id]
    items, total, conteos = wv.listar_numeros(db, "interno", None, 50, 0)
    assert [(n.chat_id, n.estado, n.interno, n.sugerido_interno) for n in items] == [
        (interno.id, "interno", "Depósito", False),
        (sugerido.id, "pendiente", None, True),
    ]
    assert (total, conteos) == (2, {"pendiente": 3, "prospecto": 0, "no_cliente": 0, "interno": 2})
    assert wv.numero(db, volvio.id).volvio_a_escribir is True

    wv.vincular(db, nuevo.id, 100, 7)
    db.expire_all()
    assert (db.get(WhatsappChat, nuevo.id).link_status, db.get(WhatsappChat, nuevo.id).cust_id) == ("vinculado", 100)
    assert db.query(ClienteContacto).one().valor_normalizado == "1100000001"

    # A discarded chat that wrote again can be discarded again; the stale read then conflicts.
    leido = db.get(WhatsappChat, volvio.id)
    db.expunge(leido)
    wv.cambiar_estado(db, volvio.id, "no_cliente", None, 7)
    assert wv.numero(db, volvio.id).estado == "no_cliente"
    with pytest.raises(ContactoError) as error:
        wv._cambiar(db, leido, {"link_status": "prospecto"})
    assert error.value.status == 409
