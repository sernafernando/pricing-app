"""CRM D4a 2b end to end on Postgres (plan §9): the seller's day is their calls and their WhatsApp conversations (the
real `crm_whatsapp_conversaciones` query, Postgres-only); the seller classifies them and the day's counters are
counted from the classes. Runs in a throwaway schema with bare stand-ins of the users and legajos. Invented data."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from itertools import count
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.anura import AnuraCuenta, AnuraLlamada
from app.models.auditoria import Auditoria
from app.models.commercial_transaction import CommercialTransaction
from app.models.crm_actividad import CrmActividadDiaria
from app.models.crm_clasificacion import CrmClasificacion
from app.models.venta_fuera_pdf import VentaFueraGbpRespaldo, VentaFueraOperacion, VentaFueraPdfCarga
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.services import crm_mail_conversaciones as crm_mail
from app.services import whatsapp_accesos
from app.services import crm_actividad as actividad
from app.services import crm_clasificaciones as clasificaciones
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    Auditoria.__table__,
    AnuraLlamada.__table__,
    AnuraCuenta.__table__,
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappNumeroInterno.__table__,
    WhatsappFamiliar.__table__,
    WhatsappAccesoCliente.__table__,
    WhatsappEnvio.__table__,
    CrmActividadDiaria.__table__,
    CrmClasificacion.__table__,
    VentaFueraPdfCarga.__table__,
    VentaFueraOperacion.__table__,
    # The metrics marker `--aplicar` writes (`vigencia.gbp_desde`, incident 11/12).
    VentaFueraGbpRespaldo.__table__,
    CommercialTransaction.__table__,
]
ANA, BETO, CUENTA, SM_ANA = 1, 2, 4343, 31
DIA = date(2026, 12, 9)
_ids = count(1)


@pytest.fixture()
def db(monkeypatch) -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    monkeypatch.setattr(actividad, "hoy", lambda: DIA)
    monkeypatch.setattr(whatsapp_accesos, "answerable", lambda db, loans: {a.id for a in loans})
    # Calls and chats only: the mail items (mail-imap E6) have their own tests.
    monkeypatch.setattr(crm_mail, "conversaciones", lambda db, ids, desde, hasta: [])
    _restore_pristine_pg_types(_TABLES)
    schema = f"crm_cl_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(
                text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY, username TEXT, sm_id INTEGER, activo BOOLEAN)")
            )
            conn.execute(text(f"INSERT INTO usuarios (id, sm_id, activo) VALUES (1, {SM_ANA}, true), (2, NULL, true)"))
            conn.execute(
                text(
                    "CREATE TABLE rrhh_empleados (id SERIAL PRIMARY KEY, usuario_id INTEGER, nombre TEXT, apellido TEXT)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE rrhh_empleado_internos (id SERIAL PRIMARY KEY, empleado_id INTEGER NOT NULL, "
                    "anura_cuenta_id BIGINT NOT NULL UNIQUE)"
                )
            )
            conn.execute(text(f"INSERT INTO rrhh_empleados (id, usuario_id) VALUES (1, {ANA})"))
            conn.execute(
                text(f"INSERT INTO rrhh_empleado_internos (empleado_id, anura_cuenta_id) VALUES (1, {CUENTA})")
            )
            # The target of crm_clasificaciones.mail_mensaje_id (mail-imap E6).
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


def _llamada(db, utc: datetime, atendida: bool) -> AnuraLlamada:
    llamada = AnuraLlamada(
        anura_id=next(_ids),
        fecha=utc,
        direccion="entrante",
        numero_externo="1144445555",
        estado="ANSWERED" if atendida else "NO ANSWER",
        segundos_facturados=30 if atendida else 0,
        cuenta_id=CUENTA,
    )
    db.add(llamada)
    db.flush()
    return llamada


def _chat_con_mensajes(db, cust_id: int | None) -> WhatsappChat:
    linea = WhatsappPhone(session="Ana_Prueba", label="Ana", sm_id=31, owner_usuario_id=ANA)
    db.add(linea)
    db.flush()
    chat = WhatsappChat(
        phone_id=linea.id,
        chat_key="5491100000001",
        jid="5491100000001@c.us",
        peer_phone="5491100000001",
        contact_name="Cliente Prueba",
        is_group=False,
        cust_id=cust_id,
        link_status="vinculado" if cust_id else "pendiente",
    )
    db.add(chat)
    db.flush()
    for hora, propio in ((14, False), (15, True)):  # 11:00 and 12:00 in Buenos Aires
        db.add(
            WhatsappMessage(
                waha_id=f"w-{next(_ids)}",
                phone_id=linea.id,
                chat_id=chat.id,
                from_me=propio,
                ts=datetime(2026, 12, 9, hora, 0, tzinfo=UTC),
                body="hola",
            )
        )
    db.flush()
    return chat


def test_calls_and_conversations_are_classified_and_counted(db) -> None:
    tarde = _llamada(db, datetime(2026, 12, 10, 2, 30, tzinfo=UTC), atendida=True)  # 23:30 on the 9th here
    _llamada(db, datetime(2026, 12, 9, 13, 0, tzinfo=UTC), atendida=False)
    _llamada(db, datetime(2026, 12, 10, 3, 30, tzinfo=UTC), atendida=True)  # 00:30 on the 10th: another day
    chat = _chat_con_mensajes(db, cust_id=55)
    db.commit()

    antes = actividad.leer_dia(db, ANA, DIA)
    assert (antes["llamadas"], antes["conversaciones"], antes["sin_clasificar"]) == (2, 1, 2)

    clasificaciones.clasificar(db, ANA, DIA, "llamada", tarde.id, "seguimiento", None)
    item = clasificaciones.clasificar(db, ANA, DIA, "whatsapp", chat.id, "cotizacion", None)
    assert (item["tipo"], item["cust_id"], item["atendida"]) == ("cotizacion", 55, True)

    dia = clasificaciones.items(db, ANA, DIA)
    assert [(i["origen"], i["tipo"]) for i in dia["items"]] == [
        ("llamada", None),  # the unanswered one, at 10:00
        ("llamada", "seguimiento"),
        ("whatsapp", "cotizacion"),
    ]
    despues = actividad.leer_dia(db, ANA, DIA)
    assert (despues["seguimientos"], despues["cotizaciones"], despues["sin_clasificar"]) == (1, 1, 0)
    filas = db.query(CrmClasificacion.origen, CrmClasificacion.fecha, CrmClasificacion.cust_id).order_by("origen")
    assert [tuple(f) for f in filas] == [("llamada", DIA, None), ("whatsapp", DIA, 55)]


def test_a_classified_chat_marked_familiar_leaves_the_counters_and_keeps_its_class(db) -> None:
    """#2594 verify: a chat marked familiar (`whatsapp_familiares`) is no longer one of the seller's items, even for
    the line's owner; its class stays stored but counts for nothing, like the item list."""
    chat = _chat_con_mensajes(db, cust_id=55)
    db.commit()
    clasificaciones.clasificar(db, ANA, DIA, "whatsapp", chat.id, "cotizacion", None)
    antes = actividad.leer_dia(db, ANA, DIA)
    assert (antes["conversaciones"], antes["cotizaciones"], antes["requerian_respuesta"]) == (1, 1, 1)

    db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone, duenio_usuario_id=ANA, created_by=ANA))
    db.commit()

    despues = actividad.leer_dia(db, ANA, DIA)
    assert (despues["conversaciones"], despues["cotizaciones"], despues["sin_clasificar"]) == (0, 0, 0)
    assert (despues["requerian_respuesta"], despues["respondidas"], despues["mediana_respuesta_whatsapp_min"]) == (
        0,
        0,
        None,
    )
    assert clasificaciones.items(db, ANA, DIA)["items"] == []
    (fila,) = db.query(CrmClasificacion.whatsapp_chat_id, CrmClasificacion.tipo).all()
    assert tuple(fila) == (chat.id, "cotizacion")


def _documento(db, fecha: date, tipo: str = "Fc", ct: int | None = None) -> None:
    if ct is not None:
        db.add(CommercialTransaction(ct_transaction=ct, comp_id=1, cust_id=55, sm_id=SM_ANA))
    db.add(
        VentaFueraOperacion(
            origen="gbp" if ct else "pdf",
            ct_transaction=ct,
            empresa="GAUSS",
            vendedor="Ana",
            cliente="Cliente Prueba",
            cliente_codigo="55",
            tipo=tipo,
            letra="A",
            punto_venta=1,
            numero=next(_ids),
            fecha=fecha,
            importe=100,
            saldo=0,
            total_lineas=80,
        )
    )
    db.flush()


def test_a_prospecto_followed_on_whatsapp_converts_on_the_first_invoice(db) -> None:
    """Owner L6 on Postgres: the chat's prospecto (its linked customer 55) converts on the first invoice, which counts
    for the seller on it (GBP sm_id 31 -> user 1); a credit note before it is no purchase."""
    chat = _chat_con_mensajes(db, cust_id=55)
    db.commit()
    clasificaciones.clasificar(db, ANA, DIA, "whatsapp", chat.id, "prospecto_nuevo", None)
    _documento(db, date(2026, 12, 8), tipo="Nc", ct=9001)
    _documento(db, DIA, ct=9002)
    db.commit()
    dia = actividad.leer_dia(db, ANA, DIA)
    assert (dia["prospectos_nuevos"], dia["nuevos_clientes"], dia["conversiones"]) == (1, 1, 1)
    assert (actividad.leer_dia(db, ANA, date(2026, 12, 8))["nuevos_clientes"]) == 0


def test_a_prospecto_on_a_chat_now_familiar_converts_nothing(db) -> None:
    """#2598 verify, privacy: a chat marked familiar is nobody's item, so its prospecto neither converts nor follows
    up; the first invoice still makes a new customer."""
    chat = _chat_con_mensajes(db, cust_id=55)
    db.commit()
    clasificaciones.clasificar(db, ANA, DIA, "whatsapp", chat.id, "prospecto_nuevo", None)
    _documento(db, DIA, ct=9101)
    db.commit()
    assert (actividad.leer_dia(db, ANA, DIA)["conversiones"]) == 1

    db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone, duenio_usuario_id=ANA, created_by=ANA))
    db.commit()

    dia = actividad.leer_dia(db, ANA, DIA)
    assert (dia["nuevos_clientes"], dia["conversiones"]) == (1, 0)
    assert db.query(CrmClasificacion).count() == 1


def test_a_chat_lent_in_the_middle_of_a_day_takes_a_class_of_each_seller(db) -> None:
    """Both had a conversation that day: neither class replaces the other."""
    chat = _chat_con_mensajes(db, None)  # 11:00 the customer, 12:00 the answer
    db.add(
        WhatsappAccesoCliente(
            usuario_id=BETO, phone_id=chat.phone_id, puede_responder=True, desde=datetime(2026, 12, 9, 16, tzinfo=UTC)
        )
    )
    for hora, propio in ((17, False), (18, True)):
        db.add(
            WhatsappMessage(
                waha_id=f"w-{next(_ids)}",
                phone_id=chat.phone_id,
                chat_id=chat.id,
                from_me=propio,
                ts=datetime(2026, 12, 9, hora, 0, tzinfo=UTC),
                body="hola",
            )
        )
    db.flush()
    for quien, tipo in ((ANA, "cotizacion"), (BETO, "seguimiento")):
        clasificaciones.clasificar(db, quien, DIA, "whatsapp", chat.id, tipo, None)

    def clases(quien):
        return [i["tipo"] for i in clasificaciones.items(db, quien, DIA)["items"] if i["origen"] == "whatsapp"]

    assert (clases(ANA), clases(BETO)) == (["cotizacion"], ["seguimiento"])
    assert [actividad.leer_dia(db, q, DIA)["sin_clasificar"] for q in (ANA, BETO)] == [0, 0]


def test_what_came_back_from_a_loan_waits_in_the_sellers_day_and_is_closed_like_in_the_inbox(db) -> None:
    chat = _chat_con_mensajes(db, None)
    antes = datetime(2026, 12, 7, 15, tzinfo=UTC)
    db.query(WhatsappMessage).delete()
    db.add(
        WhatsappMessage(
            waha_id=f"w-{next(_ids)}", phone_id=chat.phone_id, chat_id=chat.id, from_me=False, ts=antes, body="hola"
        )
    )
    chat.last_inbound_at = antes
    db.add(
        WhatsappAccesoCliente(
            usuario_id=BETO,
            phone_id=chat.phone_id,
            puede_responder=True,
            desde=datetime(2026, 12, 6, 12, tzinfo=UTC),
            revocado_at=datetime(2026, 12, 9, 12, tzinfo=UTC),
        )
    )
    db.flush()

    def pendientes(quien, fecha=DIA):
        dia = actividad.leer_dia(db, quien, fecha)
        return dia["sin_responder"], dia["cerradas_sin_respuesta"], dia["sin_clasificar"]

    assert pendientes(ANA) == (1, 0, 1)
    assert pendientes(ANA, date(2026, 12, 7)) == pendientes(BETO, date(2026, 12, 7)) == (0, 0, 0)

    item = clasificaciones.clasificar(db, ANA, DIA, "whatsapp", chat.id, "no_correspondia", None)
    assert (item["pendiente"], item["tipo"]) == (False, "no_correspondia")
    assert pendientes(ANA) == (0, 1, 0)
    # The same mark the inbox reads: kept on the day of the customer's last message.
    assert [m.fecha for m in db.query(CrmClasificacion)] == [date(2026, 12, 7)]
    assert clasificaciones.clasificar(db, ANA, DIA, "whatsapp", chat.id, None, None)["pendiente"] is True


def test_who_covered_no_longer_undoes_a_close_once_the_loan_ended(db) -> None:
    chat = _chat_con_mensajes(db, None)
    db.query(WhatsappMessage).filter_by(from_me=True).delete()
    chat.last_inbound_at = datetime(2026, 12, 9, 14, tzinfo=UTC)
    prestamo = WhatsappAccesoCliente(
        usuario_id=BETO, phone_id=chat.phone_id, puede_responder=True, desde=datetime(2026, 12, 9, 12, tzinfo=UTC)
    )
    db.add(prestamo)
    db.flush()
    clasificaciones.clasificar(db, BETO, DIA, "whatsapp", chat.id, "no_correspondia", None)
    # The test's clock is years behind: the mark is as old as the day it is about.
    db.query(CrmClasificacion).update({"clasificado_at": datetime(2026, 12, 9, 15, tzinfo=UTC)})
    prestamo.revocado_at = datetime(2026, 12, 9, 16, tzinfo=UTC)
    db.flush()

    with pytest.raises(actividad.ActividadError, match="ya terminó"):
        clasificaciones.clasificar(db, BETO, DIA, "whatsapp", chat.id, None, None)
    assert db.query(CrmClasificacion).count() == 1
