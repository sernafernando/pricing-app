"""`services.whatsapp_bandeja.listar_chats` on Postgres (WAHA bandeja B1): the effective vendedor (customer's GBP or
Pricing vendedor, else the phone's owner), the last message through a correlated subquery, "sin responder" and the
filter counts, and who reads which line (B1b: shared, own, every line, read-only customer grants; never the test
session nor an inactive phone), on the real engine. The router tests cover the rules on SQLite. Invented numbers and names."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import CrmClasificacion
from app.models.cliente_contacto import ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappEnvio,
    WhatsappChat,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.models.whatsapp_carpetas import WhatsappCarpeta, WhatsappChatCarpeta, WhatsappChatEtiqueta, WhatsappEtiqueta
from app.models.whatsapp_unread import WhatsappChatRead, WhatsappUnreadStart
from app.services import whatsapp_bandeja as wb
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp import unread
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
    WhatsappEnvio.__table__,
    WhatsappFamiliar.__table__,
    WhatsappCarpeta.__table__,
    WhatsappChatCarpeta.__table__,
    WhatsappEtiqueta.__table__,
    WhatsappChatEtiqueta.__table__,
    WhatsappUnreadStart.__table__,
    WhatsappChatRead.__table__,
    AnuraLlamada.__table__,
    # The inbox "sin responder" skips chats closed with Contactado por mail / Listo (CRM marks).
    CrmClasificacion.__table__,
]
BETO = Lector(usuario_id=1, sm_id=31)  # owns the `beto` line
OTRO = Lector(usuario_id=2, sm_id=None)  # no line of his own
AHORA = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
H = timedelta(hours=1)


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_band_{uuid.uuid4().hex[:8]}"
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


def test_inbox_list_on_postgres(db):
    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=30, sm_name="ANA VENTAS"),
            TBSalesman(comp_id=1, sm_id=31, sm_name="BETO VENTAS"),
            TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO", sm_id=30),
            TBCustomer(comp_id=1, cust_id=200, cust_name="CLIENTE DOS", sm_id=10),
            ClienteVendedor(cust_id=200, sm_id=31),
            WhatsappNumeroInterno(phone="5491100000005", label="Depósito"),
        ]
    )
    general = WhatsappPhone(session="Ventas_Prueba", label="Ventas general")
    beto = WhatsappPhone(session="Beto_Prueba", label="Beto", sm_id=31)
    prueba = WhatsappPhone(session="test", label="Prueba WAHA")
    apagado = WhatsappPhone(session="Viejo_Prueba", label="Viejo", active=False)
    db.add_all([general, beto, prueba, apagado])
    db.flush()

    def chat(phone, peer, entrada, salida=None, **extra):
        c = WhatsappChat(
            phone_id=phone.id,
            chat_key=peer,
            jid=f"{peer}@c.us",
            peer_phone=peer,
            is_group=False,
            last_message_at=AHORA - min(entrada, salida or entrada),
            last_inbound_at=AHORA - entrada,
            last_outbound_at=AHORA - salida if salida else None,
            **extra,
        )
        db.add(c)
        db.flush()
        return c

    uno = chat(general, "5491100000001", 2 * H, link_status="vinculado", cust_id=100)
    dos = chat(general, "5491100000002", 3 * H, salida=H, link_status="vinculado", cust_id=200)
    pend = chat(beto, "5491100000003", H / 2)
    interno = chat(general, "5491100000005", 4 * H)
    chat(prueba, "5491100000008", H)  # the WAHA test session: never read
    chat(apagado, "5491100000009", H)  # an inactive phone: never read
    db.execute(text("INSERT INTO usuarios (id) VALUES (1), (2)"))
    for key, c, hace, de_mi, body in (("a", uno, 3 * H, True, "viejo"), ("b", uno, 2 * H, False, "último")):
        db.add(
            WhatsappMessage(waha_id=key, phone_id=c.phone_id, chat_id=c.id, ts=AHORA - hace, from_me=de_mi, body=body)
        )
    db.commit()

    items, total, conteos, lineas = wb.listar_chats(
        db, phone_id=None, filtro=None, q=None, lector=BETO, limit=50, offset=0, ahora=AHORA
    )
    assert [i.chat_id for i in items] == [pend.id, dos.id, uno.id, interno.id]
    assert total == 4
    assert conteos == {
        "todos": 4,
        "mios": 2,
        "sin_responder": 1,
        "mios_sin_responder": 0,
        "por_vincular": 1,
        "internos": 1,
    }
    assert [x.linea for x in lineas] == ["Ventas general", "Beto"]
    por_id = {i.chat_id: i for i in items}
    assert (por_id[uno.id].vendedor.fuente, por_id[uno.id].vendedor.nombre) == ("gbp", "ANA VENTAS")
    assert (por_id[dos.id].vendedor.fuente, por_id[dos.id].vendedor.nombre) == ("pricing", "BETO VENTAS")
    assert (por_id[pend.id].vendedor.fuente, por_id[pend.id].vendedor.sm_id) == ("telefono", 31)
    assert por_id[uno.id].ultimo.texto == "último" and por_id[uno.id].sin_responder_desde == AHORA - 2 * H
    assert por_id[pend.id].ultimo is None

    mios, _, _, _ = wb.listar_chats(
        db, phone_id=None, filtro="mios", q="dos", lector=BETO, limit=50, offset=0, ahora=AHORA
    )
    assert [i.chat_id for i in mios] == [dos.id]  # the linked customer's name, within "míos"

    # Inicio "Mis pendientes": chats both "míos" and "sin responder"; None for a user with no GBP vendedor, like `mios`.
    dos.last_outbound_at = None
    db.commit()
    conteos = wb.listar_chats(db, phone_id=None, filtro=None, q=None, lector=BETO, limit=50, offset=0, ahora=AHORA)[2]
    assert (conteos["sin_responder"], conteos["mios_sin_responder"]) == (2, 1)
    conteos = wb.listar_chats(db, phone_id=None, filtro=None, q=None, lector=OTRO, limit=50, offset=0, ahora=AHORA)[2]
    assert conteos["mios"] is None and conteos["mios_sin_responder"] is None

    # B2: the chat detail (its other chats) and the message pages with the (ts, id) cursor, on Postgres.
    actual, otros = wb.chat(db, uno.id, BETO, ahora=AHORA)
    assert actual.chat_id == uno.id and otros == []
    pagina, hay_mas = wb.mensajes(db, uno.id, BETO, antes_de=None, limit=1)
    assert [m.texto for m in pagina] == ["último"] and hay_mas is True
    previa, hay_mas = wb.mensajes(db, uno.id, BETO, antes_de=pagina[0].id, limit=1)
    assert [m.texto for m in previa] == ["viejo"] and hay_mas is False

    # B1b: another user reads the shared line only; Beto's line opens with every-line reading or a live grant.
    def ver(lector):
        items, total, conteos, lineas = wb.listar_chats(
            db, phone_id=None, filtro=None, q=None, lector=lector, limit=50, offset=0, ahora=AHORA
        )
        return [i.chat_id for i in items], conteos["todos"], [x.linea for x in lineas]

    assert ver(OTRO) == ([dos.id, uno.id, interno.id], 3, ["Ventas general"])
    todas = Lector(usuario_id=2, sm_id=None, todas_lineas=True)
    assert ver(todas) == ([pend.id, dos.id, uno.id, interno.id], 4, ["Ventas general", "Beto"])
    pend.link_status, pend.cust_id = "vinculado", 200
    db.add(WhatsappAccesoCliente(usuario_id=2, cust_id=200, phone_id=beto.id, desde=AHORA - H, otorgado_por=1))
    db.commit()
    assert ver(OTRO) == ([pend.id, dos.id, uno.id, interno.id], 4, ["Ventas general", "Beto"])
    with pytest.raises(ContactoError):
        wb.mensajes(db, pend.id, Lector(usuario_id=1, sm_id=None), antes_de=None, limit=1)


def test_folders_flags_and_the_rail_on_postgres(db):
    """Carpetas PR 2 on real SQL: the inbox / folder / flag conditions, the rail grouped by folder (NULL = the inbox,
    empty folders included) and each chat's folder and flags, all within `visible()` (a familiar chat never counts)."""
    general = WhatsappPhone(session="Ventas_Prueba", label="Ventas general")
    db.add(general)
    db.flush()

    def chat(peer, entrada):
        c = WhatsappChat(
            phone_id=general.id,
            chat_key=peer,
            jid=f"{peer}@c.us",
            peer_phone=peer,
            is_group=False,
            last_message_at=AHORA - entrada,
            last_inbound_at=AHORA - entrada,
        )
        db.add(c)
        db.flush()
        return c

    uno, dos, tres, familiar = (chat(f"549110000000{i}", (i + 1) * H) for i in range(4))
    db.execute(text("INSERT INTO usuarios (id) VALUES (1), (2)"))
    obras, vacia = (
        WhatsappCarpeta(usuario_id=1, nombre="Obras", orden=1),
        WhatsappCarpeta(usuario_id=1, nombre="Vacía", orden=2),
    )
    urgente, mia = (
        WhatsappEtiqueta(nombre="Urgente", color="rojo"),
        WhatsappEtiqueta(usuario_id=1, nombre="Llamar", color="verde"),
    )
    ajena = WhatsappEtiqueta(usuario_id=2, nombre="Del otro", color="gris")
    db.add_all([obras, vacia, urgente, mia, ajena])
    db.flush()
    db.add_all(
        [
            WhatsappChatCarpeta(usuario_id=1, chat_id=uno.id, carpeta_id=obras.id),
            WhatsappChatCarpeta(usuario_id=1, chat_id=familiar.id, carpeta_id=obras.id),
            WhatsappChatEtiqueta(chat_id=uno.id, etiqueta_id=urgente.id),
            WhatsappChatEtiqueta(chat_id=dos.id, etiqueta_id=mia.id),
            WhatsappChatEtiqueta(chat_id=dos.id, etiqueta_id=ajena.id),
            WhatsappFamiliar(phone_id=general.id, numero=familiar.peer_phone),  # hidden from everyone (no owner)
        ]
    )
    db.commit()
    yo = Lector(usuario_id=1, sm_id=None)

    def ver(**filtros):
        items, total, conteos, _, carpetas = wb.listar_organizado(
            db, phone_id=None, filtro=None, q=None, lector=yo, limit=50, offset=0, ahora=AHORA, **filtros
        )
        return (
            {i.chat_id for i in items},
            total,
            conteos["todos"],
            [(c.carpeta_id, c.total, c.sin_responder) for c in carpetas],
        )

    rail = [(None, 2, 2), (obras.id, 1, 1), (vacia.id, 0, 0)]
    assert ver() == ({uno.id, dos.id, tres.id}, 3, 3, rail)
    assert ver(carpeta=obras.id) == ({uno.id}, 1, 1, rail)
    assert ver(carpeta=wb.BANDEJA) == ({dos.id, tres.id}, 2, 2, rail)
    assert ver(etiqueta=urgente.id)[:3] == ({uno.id}, 1, 1)
    items = wb.listar_organizado(db, phone_id=None, filtro=None, q=None, lector=yo, limit=50, offset=0, ahora=AHORA)[0]
    por_id = {i.chat_id: i for i in items}
    assert por_id[uno.id].carpeta_id == obras.id
    assert [e.nombre for e in por_id[dos.id].etiquetas] == ["Llamar"]  # never someone else's personal flag
    with pytest.raises(ContactoError):
        ver(etiqueta=ajena.id)


def test_a_familiar_chat_on_an_owned_line_is_only_its_owners_in_folders_and_flags(db):
    """#2568 on an OWNED line: the owner (user 1) has the familiar chat in his folder, his flag and his rail; an admin
    reading every line (user 2) never gets it in a folder count, a flag filter or the list, even with his own folder
    row and flag on it (put there before it was marked familiar)."""
    db.execute(text("INSERT INTO usuarios (id) VALUES (1), (2)"))
    propia = WhatsappPhone(session="Duenio_Prueba", label="Línea de Ana", owner_usuario_id=1)
    db.add(propia)
    db.flush()
    familiar = WhatsappChat(
        phone_id=propia.id,
        chat_key="5491100000077",
        jid="5491100000077@c.us",
        peer_phone="5491100000077",
        is_group=False,
        last_message_at=AHORA - 2 * H,
        last_inbound_at=AHORA - 2 * H,
    )
    carpetas = {u: WhatsappCarpeta(usuario_id=u, nombre="Casa", orden=1) for u in (1, 2)}
    urgente = WhatsappEtiqueta(nombre="Urgente", color="rojo")
    db.add_all([familiar, *carpetas.values(), urgente])
    db.flush()
    db.add_all(
        [
            *(WhatsappChatCarpeta(usuario_id=u, chat_id=familiar.id, carpeta_id=c.id) for u, c in carpetas.items()),
            WhatsappChatEtiqueta(chat_id=familiar.id, etiqueta_id=urgente.id),
            # #2568 @c59f7e04b: the mark is bound to the owner who made it.
            WhatsappFamiliar(phone_id=propia.id, numero=familiar.peer_phone, duenio_usuario_id=1),
        ]
    )
    db.commit()

    def ver(lector, **filtros):
        items, total, conteos, _, rail = wb.listar_organizado(
            db, phone_id=None, filtro=None, q=None, lector=lector, limit=50, offset=0, ahora=AHORA, **filtros
        )
        return [i.chat_id for i in items], total, conteos["todos"], [(c.carpeta_id, c.total) for c in rail]

    duenio = Lector(usuario_id=1, sm_id=None)
    admin = Lector(usuario_id=2, sm_id=None, todas_lineas=True)
    assert ver(duenio, carpeta=carpetas[1].id) == ([familiar.id], 1, 1, [(None, 0), (carpetas[1].id, 1)])
    assert ver(duenio, etiqueta=urgente.id)[:3] == ([familiar.id], 1, 1)
    assert ver(admin) == ([], 0, 0, [(None, 0), (carpetas[2].id, 0)])
    assert ver(admin, carpeta=carpetas[2].id)[:3] == ([], 0, 0)
    assert ver(admin, etiqueta=urgente.id)[:3] == ([], 0, 0)


def test_unread_per_user_on_postgres(db):
    general = WhatsappPhone(session="Ventas_Prueba", label="Ventas general")
    db.add(general)
    db.flush()
    chat = WhatsappChat(
        phone_id=general.id,
        chat_key="1",
        jid="1@c.us",
        peer_phone="5491100000001",
        is_group=False,
        last_message_at=AHORA,
    )
    db.add(chat)
    db.execute(text("INSERT INTO usuarios (id) VALUES (1), (2) ON CONFLICT DO NOTHING"))
    db.commit()
    for usuario in (1, 2, 1):
        unread.ensure_start(db, usuario)
    ids = []
    for i in range(3):
        m = WhatsappMessage(
            waha_id=f"U{i}",
            phone_id=general.id,
            chat_id=chat.id,
            from_me=False,
            ts=datetime.now(timezone.utc) + H,
            has_media=False,
        )
        db.add(m)
        db.flush()
        ids.append(m.id)
    assert unread.counts(db, 1, [chat.id]) == {chat.id: (3, False)}
    assert unread.mark_read(db, 1, chat.id, ids[1]) is True
    assert unread.mark_read(db, 1, chat.id, ids[0]) is False  # never back
    assert unread.counts(db, 1, [chat.id]) == {chat.id: (1, False)}
    assert (unread.mark_unread(db, 1, chat.id), unread.mark_unread(db, 1, chat.id)) == (True, False)
    assert unread.counts(db, 1, [chat.id]) == {chat.id: (1, True)}
    assert unread.mark_read(db, 1, chat.id, ids[2]) is True
    assert unread.counts(db, 1, [chat.id]) == {}
    assert unread.counts(db, 2, [chat.id]) == {chat.id: (3, False)}
    # Someone who gets WhatsApp now: nothing before their first opening counts.
    db.execute(text("INSERT INTO usuarios (id) VALUES (3)"))
    assert unread.counts(db, 3, [chat.id]) == {}
    unread.ensure_start(db, 3)
    assert unread.counts(db, 3, [chat.id]) == {}
