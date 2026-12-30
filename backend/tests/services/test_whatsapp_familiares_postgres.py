"""Familiar chats on Postgres (handoffs/whatsapp-familiar-plan.md F1; owner L10: "esos solo los puede ver quién es el
dueño de la línea"): a number marked familiar on a line hides its chat there from everyone but the line's owner
(`whatsapp_phones.owner_usuario_id`), in every read path: inbox list, search, counters, detail, other chats, messages,
media, the customers' chats, the linker, the customer's last contact; and a non-owner cannot send to it. A line without
an owner hides its familiar chats from everyone. Invented numbers and names."""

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
from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import CrmClasificacion
from app.models.cliente_contacto import ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.services import whatsapp_bandeja as wb
from app.services import whatsapp_vinculos as wv
from app.services.anura import contacto_cliente
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp import envios
from app.services.whatsapp.messages import map_message
from app.services.whatsapp.reconcile import store_messages
from app.services.whatsapp_accesos import Lector
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    TBCustomer.__table__,
    TBSalesman.__table__,
    ClienteVendedor.__table__,
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappNumeroInterno.__table__,
    WhatsappAccesoCliente.__table__,
    WhatsappFamiliar.__table__,
    WhatsappEnvio.__table__,
    Auditoria.__table__,
    AnuraLlamada.__table__,
    # The inbox "sin responder" skips chats closed with Contactado por mail / Listo (CRM marks).
    CrmClasificacion.__table__,
]
AHORA = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
H = timedelta(hours=1)
FAMILIAR = "5491100000001"
CLIENTE = "5491100000002"

DUENO = Lector(usuario_id=1, sm_id=31)  # owns the seller line
ADMIN = Lector(usuario_id=2, sm_id=None, todas_lineas=True)  # ADMIN reads every line by role
DANIELA = Lector(usuario_id=3, sm_id=None, todas_lineas=True)  # whatsapp.ver_todas_lineas
GRANT = Lector(usuario_id=4, sm_id=None)  # a read grant for the customer on the seller line
MISMO_SM = Lector(usuario_id=5, sm_id=31)  # another user with the same GBP vendedor: reads the line, owns nothing
NO_DUENOS = (ADMIN, DANIELA, GRANT, MISMO_SM)


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_fam_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, username TEXT, activo BOOLEAN NOT NULL DEFAULT true)"
                )
            )
            conn.execute(text("INSERT INTO usuarios (id) VALUES (1), (2), (3), (4), (5)"))
            # The target of crm_clasificaciones.mail_mensaje_id (mail-imap E6).
            conn.execute(text("CREATE TABLE mail_mensajes (id BIGINT PRIMARY KEY)"))
            for table in _TABLES:
                table.create(bind=conn)
            # W4's hand-offs, only the columns "Míos" reads (the real table also points at envíos and legajos).
            conn.execute(
                text(
                    "CREATE TABLE whatsapp_derivaciones (id BIGSERIAL PRIMARY KEY, chat_id BIGINT NOT NULL, "
                    "usuario_id INTEGER NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
            )
        session = sessionmaker(bind=engine)()
        yield session
    finally:
        if session is not None:
            session.close()
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _ingerir(db, phone, numero, waha_id, ts, media=False):
    """A customer's message through the reconcile's own store, as the poller and the webhook store it."""
    raw = {
        "id": waha_id,
        "timestamp": int(ts.timestamp()),
        "_data": {"Info": {"Chat": f"{numero}@c.us"}},
        "fromMe": False,
        "body": "hola",
        "hasMedia": media,
    }
    mapped = map_message(raw, {})
    assert mapped is not None
    store_messages(db, phone.id, [mapped])
    db.commit()
    return db.query(WhatsappChat).filter_by(phone_id=phone.id, peer_phone=numero).one()


@pytest.fixture()
def escena(db):
    """A seller line with a familiar number PRE-LOADED before any chat exists, then a customer and the familiar
    writing in; the same familiar number also writes on the shared line (there it is no familiar)."""
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO", cust_cellphone="1100000002"))
    general = WhatsappPhone(session="Ventas_Prueba", label="General", numero="5491100000860")
    agus = WhatsappPhone(
        session="Vendedor_Prueba", label="Vendedor", sm_id=31, owner_usuario_id=1, numero="5491100000860"
    )
    db.add_all([general, agus])
    db.flush()
    db.add(WhatsappFamiliar(phone_id=agus.id, numero=FAMILIAR, created_by=1, duenio_usuario_id=1))
    db.commit()

    cliente = _ingerir(db, agus, CLIENTE, "false_c1", AHORA - 3 * H)
    familiar = _ingerir(db, agus, FAMILIAR, "false_f1", AHORA - H, media=True)
    en_general = _ingerir(db, general, FAMILIAR, "false_g1", AHORA - 5 * H)
    for chat in (cliente, familiar):
        chat.link_status, chat.cust_id = "vinculado", 100
    db.add(WhatsappAccesoCliente(usuario_id=4, cust_id=100, phone_id=agus.id, desde=datetime(2026, 1, 1, tzinfo=UTC)))
    db.commit()
    return SimpleNamespace(general=general, agus=agus, cliente=cliente, familiar=familiar, en_general=en_general)


def _lista(db, lector, q=None):
    items, total, conteos, _ = wb.listar_chats(
        db, phone_id=None, filtro=None, q=q, lector=lector, limit=50, offset=0, ahora=AHORA
    )
    return [i.chat_id for i in items], total, conteos["todos"]


def test_the_owner_sees_his_familiar_chat_everywhere(db, escena):
    e = escena
    ids, total, todos = _lista(db, DUENO)
    assert e.familiar.id in ids and (total, todos) == (3, 3)
    assert e.familiar.id in _lista(db, DUENO, q="00000001")[0]
    assert wb.chat(db, e.familiar.id, DUENO, ahora=AHORA)[0].chat_id == e.familiar.id
    assert len(wb.mensajes(db, e.familiar.id, DUENO, antes_de=None, limit=10)[0]) == 1
    media = db.query(WhatsappMessage).filter_by(chat_id=e.familiar.id).one()
    assert wb.mensaje_con_media(db, media.id, DUENO) is not None
    assert wb.chats_de_clientes(db, [100], DUENO, ahora=AHORA) == {100: e.familiar.id}
    otros = wb.chat(db, e.en_general.id, DUENO, ahora=AHORA)[1]
    assert e.familiar.id in [c.chat_id for c in otros]


def test_a_new_line_owner_inherits_the_marks_hidden_and_the_old_owner_loses_them(db, escena):
    """Orchestrator: "familiar marks are bound to the owner who made/received them; when a line's owner changes,
    existing familiar chats stay hidden from EVERYONE (new owner included) until the new owner re-marks/unmarks;
    config can never read them." Whoever becomes the owner (a config user appointing himself included) sees nothing."""
    e = escena
    e.agus.owner_usuario_id, e.agus.owner_asignado_por = 2, 2
    db.commit()
    for lector in (Lector(usuario_id=2, sm_id=None, todas_lineas=True), DUENO):
        assert e.familiar.id not in _lista(db, lector)[0]
        with pytest.raises(ContactoError) as error:
            wb.chat(db, e.familiar.id, lector, ahora=AHORA)
        assert error.value.status == 404


def test_an_unbound_mark_is_hidden_even_from_the_line_owner(db, escena):
    """A mark bound to nobody (a pre-load on a line without an owner) is inherited by whoever owns the line later."""
    db.query(WhatsappFamiliar).update({WhatsappFamiliar.duenio_usuario_id: None})
    db.commit()
    assert escena.familiar.id not in _lista(db, DUENO)[0]


@pytest.mark.parametrize("lector", NO_DUENOS, ids=["admin", "ver_todas_lineas", "grant", "mismo_sm_id"])
def test_a_familiar_chat_is_hidden_from_everyone_but_the_line_owner(db, escena, lector):
    e = escena
    ids, total, todos = _lista(db, lector)
    assert e.familiar.id not in ids and e.cliente.id in ids
    assert total == todos == len(ids)  # the counters never count it
    assert e.familiar.id not in _lista(db, lector, q="00000001")[0]
    with pytest.raises(ContactoError) as error:
        wb.chat(db, e.familiar.id, lector, ahora=AHORA)
    assert error.value.status == 404
    with pytest.raises(ContactoError):
        wb.mensajes(db, e.familiar.id, lector, antes_de=None, limit=10)
    media = db.query(WhatsappMessage).filter_by(chat_id=e.familiar.id).one()
    assert wb.mensaje_con_media(db, media.id, lector) is None
    assert wb.chats_de_clientes(db, [100], lector, ahora=AHORA) == {100: e.cliente.id}
    if lector.todas_lineas:  # the same number on the shared line never leads to the familiar chat
        otros = wb.chat(db, e.en_general.id, lector, ahora=AHORA)[1]
        assert e.familiar.id not in [c.chat_id for c in otros]


def test_a_non_owner_cannot_send_to_a_familiar_chat_and_waha_is_never_called(db, escena):
    pedidos = []
    sender = SimpleNamespace(
        session_info=lambda session: SesionWaha("WORKING", "5491100000860"),
        send_text=lambda *a, **k: pedidos.append(a) or {},
    )
    usuario = SimpleNamespace(id=5, sm_id=31)  # may write on the line (same vendedor), but owns nothing
    with pytest.raises(ContactoError) as error:
        envios.enviar_texto(db, usuario, MISMO_SM, escena.familiar.id, "Hola", "c-fam-0001", sender=sender)
    assert error.value.status == 404 and pedidos == []
    assert db.query(WhatsappEnvio).count() == 0


def test_the_linker_hides_familiar_chats_from_non_owners(db, escena):
    e = escena
    e.familiar.link_status, e.familiar.cust_id = "pendiente", None
    db.commit()
    assert e.familiar.id not in [n.chat_id for n in wv.buscar_numeros(db, None, usuario_id=2)]
    assert e.familiar.id not in [n.chat_id for n in wv.buscar_numeros(db, None)]  # no user: hidden, fail-closed
    # The owner sees his familiar chat, but a number is one row and never by a familiar chat: its General chat.
    assert [n.chat_id for n in wv.buscar_numeros(db, None, usuario_id=1)] == [e.en_general.id]
    items, total, conteos = wv.listar_numeros(db, "pendiente", None, 50, 0, usuario_id=2)
    assert [n.chat_id for n in items] == [e.en_general.id] and total == 1 and conteos["pendiente"] == 1
    assert wv.listar_numeros(db, "pendiente", None, 50, 0, usuario_id=1)[2]["pendiente"] == 1
    for accion in (
        lambda: wv.numero(db, e.familiar.id, usuario_id=2),
        lambda: wv.vincular(db, e.familiar.id, 100, 2),
        lambda: wv.cambiar_estado(db, e.familiar.id, "prospecto", None, 2),
    ):
        with pytest.raises(ContactoError) as error:
            accion()
        assert error.value.status == 404
    assert wv.numero(db, e.familiar.id, usuario_id=1).chat_id == e.familiar.id


def test_the_last_contact_never_comes_from_a_familiar_chat(db, escena):
    # The familiar chat (1 h ago) is newer than the same number on the shared line (5 h ago).
    assert contacto_cliente._ultimo_whatsapp(db, ["1100000001"]) == AHORA - 5 * H


def test_a_familiar_chat_on_a_line_without_owner_is_hidden_from_everyone(db, escena):
    db.add(WhatsappFamiliar(phone_id=escena.general.id, numero=FAMILIAR))
    db.commit()
    for lector in (DUENO, *NO_DUENOS):
        assert escena.en_general.id not in _lista(db, lector)[0]


def test_config_preloads_a_number_then_never_reads_its_chat(db):
    """F3, end to end: config loads a familiar number on an inactive line, the line is activated and the chat is
    ingested; config (even reading every line) gets nothing, the owner gets it."""
    from app.services import whatsapp_lineas

    agus = WhatsappPhone(
        session="Vendedor_Prueba", label="Vendedor", owner_usuario_id=1, active=False, numero="5491100000860"
    )
    db.add(agus)
    db.commit()
    config = SimpleNamespace(id=2)
    r = whatsapp_lineas.precargar(db, config, agus.id, ["11 0000-0001"], es_config=True)
    assert r == {"agregados": 1, "ya_estaban": 0, "invalidos": 0, "internos": 0, "vinculados": 0, "rechazados": []}
    agus.active = True
    db.commit()
    chat = _ingerir(db, agus, FAMILIAR, "false_f9", AHORA - H)
    for lector in (Lector(usuario_id=2, sm_id=None), Lector(usuario_id=2, sm_id=None, todas_lineas=True)):
        assert chat.id not in _lista(db, lector)[0]
        with pytest.raises(ContactoError) as error:
            wb.chat(db, chat.id, lector, ahora=AHORA)
        assert error.value.status == 404
        with pytest.raises(ContactoError):
            wb.mensajes(db, chat.id, lector, antes_de=None, limit=10)
    assert chat.id in _lista(db, DUENO)[0]


@pytest.mark.parametrize("lector", [GRANT, MISMO_SM], ids=["grant", "mismo_sm_id"])
def test_a_grant_holder_or_a_same_vendedor_user_never_unlinks_nor_sees_it_among_other_chats(db, escena, lector):
    e = escena  # the familiar chat was linked to customer 100 before its number was loaded, like the customer's chat
    with pytest.raises(ContactoError) as error:
        wv.desvincular(db, e.familiar.id, lector.usuario_id)
    assert error.value.status == 404
    db.expire_all()
    assert db.get(WhatsappChat, e.familiar.id).link_status == "vinculado"
    otros = wb.chat(db, e.cliente.id, lector, ahora=AHORA)[1]  # same customer: the familiar chat would be "otro"
    assert e.familiar.id not in [c.chat_id for c in otros]
    assert e.familiar.id in [c.chat_id for c in wb.chat(db, e.cliente.id, DUENO, ahora=AHORA)[1]]


def test_a_concurrent_preload_of_the_same_number_counts_it_as_already_there(db):
    """Two pre-loads race: the other one stores the number after this one read the line's numbers and before it
    inserts. No 500: the number counts as `ya_estaban` and is stored once."""
    from sqlalchemy import event

    from app.services import whatsapp_lineas

    agus = WhatsappPhone(
        session="Vendedor_Prueba", label="Vendedor", owner_usuario_id=1, active=False, numero="5491100000860"
    )
    db.add(agus)
    db.commit()
    engine = db.get_bind()
    otra = {"hecho": False}

    def antes(conn, cursor, statement, parameters, context, executemany):
        if not otra["hecho"] and statement.lstrip().upper().startswith("INSERT INTO WHATSAPP_FAMILIARES"):
            otra["hecho"] = True
            with engine.connect() as c:
                c.execute(
                    text("INSERT INTO whatsapp_familiares (phone_id, numero) VALUES (:p, :n)"),
                    {"p": agus.id, "n": FAMILIAR},
                )
                c.commit()

    event.listen(engine, "before_cursor_execute", antes)
    try:
        r = whatsapp_lineas.precargar(db, SimpleNamespace(id=2), agus.id, ["11 0000-0001"], es_config=True)
    finally:
        event.remove(engine, "before_cursor_execute", antes)
    assert otra["hecho"]
    assert r == {"agregados": 0, "ya_estaban": 1, "invalidos": 0, "internos": 0, "vinculados": 0, "rechazados": []}
    assert db.query(WhatsappFamiliar).count() == 1


def test_a_mark_racing_a_preload_of_the_same_number_is_no_500(db):
    """The owner marks a chat while a pre-load stores its number: the mark stays idempotent (no IntegrityError), the
    number is stored once and the chat ends up familiar."""
    from sqlalchemy import event

    from app.services import whatsapp_lineas

    agus = WhatsappPhone(
        session="Vendedor_Prueba", label="Vendedor", sm_id=31, owner_usuario_id=1, numero="5491100000860"
    )
    db.add(agus)
    db.commit()
    chat = _ingerir(db, agus, FAMILIAR, "false_m1", AHORA - H)
    engine = db.get_bind()
    otra = {"hecho": False}

    def antes(conn, cursor, statement, parameters, context, executemany):
        if not otra["hecho"] and statement.lstrip().upper().startswith("INSERT INTO WHATSAPP_FAMILIARES"):
            otra["hecho"] = True
            with engine.connect() as c:
                c.execute(
                    text("INSERT INTO whatsapp_familiares (phone_id, numero, duenio_usuario_id) VALUES (:p, :n, 1)"),
                    {"p": agus.id, "n": FAMILIAR},
                )
                c.commit()

    event.listen(engine, "before_cursor_execute", antes)
    try:
        assert whatsapp_lineas.marcar(db, SimpleNamespace(id=1), DUENO, chat.id, True) is True
    finally:
        event.remove(engine, "before_cursor_execute", antes)
    assert otra["hecho"]
    assert db.query(WhatsappFamiliar).count() == 1
    assert chat.id not in _lista(db, MISMO_SM)[0]
