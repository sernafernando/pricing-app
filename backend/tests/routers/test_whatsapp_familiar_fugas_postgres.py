"""Adversarial leak suite for WhatsApp familiar chats (handoffs/whatsapp-familiar-plan.md; owner L10: "esos solo los
puede ver quién es el dueño de la línea"), through the real HTTP endpoints on Postgres.

Every read path of the plan's table is hit as each user who is NOT the line's owner: SUPERADMIN, an ADMIN with every
WhatsApp permission, a Daniela-like `whatsapp.ver_todas_lineas` override, a vacation cover with `whatsapp.responder`
and a read grant for the customer, another user with the owner's GBP vendedor, the linker (`whatsapp.vincular`) and
`whatsapp.config`. None of them gets anything of a familiar chat: it is absent from lists, searches and counters,
404/403 by id, never sent to, never linked or labelled, and no answer carries its number, contact name or text. The
owner gets it. Invented numbers, names and texts only (the repo is public)."""

from __future__ import annotations

import ast
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.whatsapp.waha_client import SesionWaha
from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.main import app
from app.models.anura import AnuraLlamada
from app.models.auditoria import Auditoria
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.crm_clasificacion import CrmClasificacion
from app.models.empresa import Empresa
from app.models.odoo_cliente import AltaClienteEnCurso
from app.models.rrhh_empleado import RRHHEmpleado
from app.models.rrhh_motivo_baja import RRHHMotivoBaja
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.usuario import RolUsuario, Usuario
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappDerivacion,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.models.whatsapp_carpetas import WhatsappCarpeta, WhatsappChatCarpeta, WhatsappChatEtiqueta, WhatsappEtiqueta
from app.models.whatsapp_unread import WhatsappChatRead, WhatsappUnreadStart
from app.services.anura import contacto_cliente
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    TBCustomer.__table__,
    TBSalesman.__table__,
    ClienteVendedor.__table__,
    ClienteContacto.__table__,
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappMessage.__table__,
    WhatsappNumeroInterno.__table__,
    WhatsappAccesoCliente.__table__,
    WhatsappFamiliar.__table__,
    WhatsappEnvio.__table__,
    # The inbox's "míos" reads the chat's latest hand-off (W4); a hand-off names the legajo it went to.
    Empresa.__table__,
    RRHHMotivoBaja.__table__,
    RRHHEmpleado.__table__,
    WhatsappDerivacion.__table__,
    # The inbox reads my folders and flags (carpetas PR 2).
    WhatsappCarpeta.__table__,
    WhatsappChatCarpeta.__table__,
    WhatsappEtiqueta.__table__,
    WhatsappChatEtiqueta.__table__,
    WhatsappUnreadStart.__table__,
    AltaClienteEnCurso.__table__,  # the chat detail tells a create still going on
    WhatsappChatRead.__table__,
    Auditoria.__table__,
    AnuraLlamada.__table__,
    # The inbox "sin responder" skips chats closed with Contactado por mail / Listo (CRM marks).
    CrmClasificacion.__table__,
]
AHORA = datetime.now(UTC).replace(microsecond=0)
H = timedelta(hours=1)

# The seller line's familiar numbers (invented): one pending, one labelled as an internal number, one linked to the
# customer before it was marked (so a read grant for that customer would reach it without the familiar rule).
FAM_PENDIENTE, FAM_INTERNO, FAM_VINCULADO = "5491100000011", "5491100000012", "5491100000013"
CLIENTE = "5491100000021"  # a normal customer chat on the same line
FAMILIARES = (FAM_PENDIENTE, FAM_INTERNO, FAM_VINCULADO)
# What a familiar chat must never reveal: numbers (full and national), contact names and texts. FAM_PENDIENTE's
# number is left out on purpose: it is also an ordinary chat on the shared line, where everyone may see it (the
# familiar mark is per line), so that chat is checked by id instead.
SECRETOS = (
    *(n for n in FAMILIARES if n != FAM_PENDIENTE),
    *(n[3:] for n in FAMILIARES if n != FAM_PENDIENTE),
    "Familiar Prueba Uno",
    "Familiar Prueba Dos",
    "Familiar Prueba Tres",
    "texto familiar privado",
)
WA = ("whatsapp.ver", "whatsapp.responder", "whatsapp.vincular", "whatsapp.config", "whatsapp.ver_todas_lineas")


def _usuario(uid: int, nombre: str, permisos: tuple[str, ...], sm_id: Optional[int] = None, rol=RolUsuario.VENTAS):
    usuario = Usuario(id=uid, nombre=nombre, username=nombre.lower(), email=f"u{uid}@prueba.test", sm_id=sm_id, rol=rol)
    if rol != RolUsuario.SUPERADMIN:
        usuario._permisos_cache = set(permisos)  # what get_current_user preloads
    return usuario


DUENO = _usuario(1, "Dueno", ("whatsapp.ver", "whatsapp.responder", "whatsapp.vincular"), sm_id=31)
NO_DUENOS = {
    "superadmin": _usuario(2, "Super", (), rol=RolUsuario.SUPERADMIN),
    "admin": _usuario(3, "Admin", WA, rol=RolUsuario.ADMIN),
    "ver_todas_lineas": _usuario(4, "Daniela", ("whatsapp.ver", "whatsapp.ver_todas_lineas")),
    "cobertura_vacaciones": _usuario(5, "Cobertura", ("whatsapp.ver", "whatsapp.responder")),  # + a read grant
    "mismo_vendedor": _usuario(6, "MismoSm", ("whatsapp.ver", "whatsapp.responder"), sm_id=31),
    "vinculador": _usuario(7, "Vinculador", ("whatsapp.vincular",)),
    "config": _usuario(8, "Config", ("whatsapp.ver", "whatsapp.config")),
}


@pytest.fixture()
def pg() -> Iterator[Session]:
    """This suite's own Postgres schema (not `db`: the routers' autouse seed writes through `db`)."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_fuga_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre VARCHAR, username VARCHAR, "
                    "activo BOOLEAN NOT NULL DEFAULT true)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO usuarios (id, nombre, username) SELECT g, 'u' || g, 'u' || g FROM generate_series(1, 8) g"
                )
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


@pytest.fixture()
def escena(pg):
    """The seller line (owner: user 1, GBP vendedor 31) with three familiar chats and a normal customer chat; the
    shared line has the pending familiar's number as an ordinary chat; user 5 holds a read grant for customer 100."""
    pg.add_all(
        [
            TBSalesman(comp_id=1, sm_id=31, sm_name="VENDEDOR PRUEBA"),
            TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE PRUEBA", sm_id=31, cust_cellphone="1100000021"),
            # A customer whose phone is the familiar number: its last contact must come from the shared line only.
            TBCustomer(comp_id=1, cust_id=200, cust_name="OTRO CLIENTE", sm_id=31, cust_cellphone="1100000011"),
            WhatsappNumeroInterno(phone=FAM_INTERNO, label="Familiar Prueba Dos"),
        ]
    )
    general = WhatsappPhone(session="Ventas_Prueba", label="General", numero="5491100000860")
    linea = WhatsappPhone(
        session="Vendedor_Prueba", label="Vendedor", sm_id=31, owner_usuario_id=1, numero="5491100000860"
    )
    pg.add_all([general, linea])
    pg.flush()

    def chat(phone, numero, nombre, hace, **extra):
        c = WhatsappChat(
            phone_id=phone.id,
            chat_key=numero,
            jid=f"{numero}@c.us",
            peer_phone=numero,
            contact_name=nombre,
            is_group=False,
            last_message_at=AHORA - hace,
            last_inbound_at=AHORA - hace,
            **extra,
        )
        pg.add(c)
        pg.flush()
        pg.add(
            WhatsappMessage(
                waha_id=f"false_{numero}@c.us_{uuid.uuid4().hex[:8]}",
                phone_id=phone.id,
                chat_id=c.id,
                ts=AHORA - hace,
                from_me=False,
                body="texto familiar privado" if numero in FAMILIARES and phone is linea else "hola",
                has_media=numero == FAM_PENDIENTE and phone is linea,
                media_mimetype="image/jpeg" if numero == FAM_PENDIENTE and phone is linea else None,
            )
        )
        return c

    cliente = chat(linea, CLIENTE, "Cliente Prueba", 5 * H, link_status="vinculado", cust_id=100)
    pendiente = chat(linea, FAM_PENDIENTE, "Familiar Prueba Uno", 2 * H)
    interno = chat(linea, FAM_INTERNO, "Familiar Prueba Dos", 3 * H)
    vinculado = chat(linea, FAM_VINCULADO, "Familiar Prueba Tres", H, link_status="vinculado", cust_id=100)
    en_general = chat(general, FAM_PENDIENTE, "Contacto General", 6 * H)
    for numero in FAMILIARES:
        # bound to the line's owner: a mark shows its chat only to the owner it is bound to (#2568)
        pg.add(WhatsappFamiliar(phone_id=linea.id, numero=numero, created_by=1, duenio_usuario_id=1))
    pg.add(WhatsappAccesoCliente(usuario_id=5, cust_id=100, phone_id=linea.id, desde=AHORA - 30 * 24 * H))
    pg.commit()
    media = pg.query(WhatsappMessage.id).filter_by(chat_id=pendiente.id).scalar()
    return SimpleNamespace(
        general=general,
        linea=linea,
        cliente=cliente.id,
        en_general=en_general.id,
        familiares={pendiente.id, interno.id, vinculado.id},
        pendiente=pendiente.id,
        vinculado=vinculado.id,
        media=media,
    )


@pytest.fixture()
def como(pg):
    """`como(usuario)`: a TestClient whose requests run as that user against this schema."""

    def _db():
        yield pg

    clientes = []

    def _como(usuario: Usuario) -> TestClient:
        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_async_db] = _db
        app.dependency_overrides[get_current_user] = lambda: usuario
        cliente = TestClient(app, raise_server_exceptions=False)
        clientes.append(cliente)
        return cliente

    yield _como
    for key in (get_db, get_async_db, get_current_user):
        app.dependency_overrides.pop(key, None)


@pytest.fixture()
def sin_waha(monkeypatch):
    """Any WAHA call from a request fails the test: a non-owner must be refused before WhatsApp is touched."""
    llamadas = []

    def _prohibido(*args, **kwargs):
        llamadas.append(args)
        raise AssertionError("WAHA was called")

    monkeypatch.setattr("app.services.whatsapp.envios._sender", _prohibido)
    monkeypatch.setattr("app.services.whatsapp_media.WahaClient", _prohibido, raising=False)
    return llamadas


def _sin_rastro(respuesta) -> None:
    """Nothing of a familiar chat in the answer: no number (full or national), contact name or text."""
    for secreto in SECRETOS:
        assert secreto not in respuesta.text, f"{secreto!r} leaked: {respuesta.request.method} {respuesta.request.url}"


def _ids(respuesta) -> set[int]:
    return {item["chat_id"] for item in respuesta.json()["items"]} if respuesta.status_code == 200 else set()


def _negado(respuesta) -> bool:
    """Refused: 404 (does not exist for this user) or 403 (no permission). Never a 200, never a 500."""
    return respuesta.status_code in (403, 404)


PERSONAS = pytest.mark.parametrize("persona", list(NO_DUENOS), ids=list(NO_DUENOS))


# --- #1-#3: inbox list, search, every counter ------------------------------------------------------------------------


@PERSONAS
def test_the_inbox_list_and_every_counter_leave_familiar_chats_out(como, escena, persona):
    cliente = como(NO_DUENOS[persona])
    for filtro in (None, "mios", "sin_responder", "por_vincular", "internos"):
        respuesta = cliente.get("/api/whatsapp/chats", params={"limit": 100, **({"filtro": filtro} if filtro else {})})
        assert respuesta.status_code in (200, 403)
        _sin_rastro(respuesta)
        assert not _ids(respuesta) & escena.familiares
        if respuesta.status_code == 200:  # every counter equals what its own list shows: a hidden chat is not counted
            cuerpo = respuesta.json()
            conteo = cuerpo["conteos"][filtro or "todos"]  # `mios` is None for a user who is no GBP vendedor
            assert (conteo or 0) == cuerpo["total"] == len(cuerpo["items"])


@PERSONAS
@pytest.mark.parametrize("q", ["Familiar Prueba", "00000011", "1100000012", "texto familiar"])
def test_the_inbox_search_never_finds_a_familiar_chat(como, escena, persona, q):
    respuesta = como(NO_DUENOS[persona]).get("/api/whatsapp/chats", params={"q": q, "limit": 100})
    assert respuesta.status_code in (200, 403)
    _sin_rastro(respuesta)
    assert not _ids(respuesta) & escena.familiares


# --- #5, #6, #9, #11: detail, other chats, messages, media ------------------------------------------------------------


@PERSONAS
def test_a_familiar_chat_its_messages_and_its_media_are_refused_by_id(como, escena, persona, sin_waha):
    cliente = como(NO_DUENOS[persona])
    for chat_id in escena.familiares:
        for ruta in (
            f"/api/whatsapp/chats/{chat_id}",
            f"/api/whatsapp/chats/{chat_id}/mensajes",
            f"/api/whatsapp/chats/{chat_id}/productos",
        ):
            respuesta = cliente.get(ruta)
            assert _negado(respuesta), (ruta, respuesta.status_code)
            _sin_rastro(respuesta)
    for params in ({}, {"miniatura": "true"}):
        respuesta = cliente.get(f"/api/whatsapp/mensajes/{escena.media}/media", params=params)
        assert _negado(respuesta)
        _sin_rastro(respuesta)
    assert sin_waha == []


@PERSONAS
def test_the_same_number_on_the_shared_line_never_leads_to_the_familiar_chat(como, escena, persona):
    respuesta = como(NO_DUENOS[persona]).get(f"/api/whatsapp/chats/{escena.en_general}")
    if respuesta.status_code == 200:
        assert not {c["chat_id"] for c in respuesta.json()["otros_chats"]} & escena.familiares
    _sin_rastro(respuesta)


@PERSONAS
def test_the_normal_customer_chat_shows_no_familiar_detail(como, escena, persona):
    respuesta = como(NO_DUENOS[persona]).get(f"/api/whatsapp/chats/{escena.cliente}")
    if respuesta.status_code == 200:
        assert not {c["chat_id"] for c in respuesta.json()["otros_chats"]} & escena.familiares
    _sin_rastro(respuesta)


# --- #12: customers' chats (Métricas "Clientes" ranking, the ficha's "Chats de WhatsApp") ----------------------------


@PERSONAS
def test_the_customers_chats_never_point_at_a_familiar_chat(como, escena, persona):
    # The familiar chat linked to customer 100 is its newest: without the rule it would be the one returned.
    respuesta = como(NO_DUENOS[persona]).post("/api/whatsapp/chats/de-clientes", json={"cust_ids": [100, 200]})
    assert respuesta.status_code in (200, 403)
    if respuesta.status_code == 200:
        assert not set(respuesta.json()["chats"].values()) & escena.familiares


# --- #13: sending -----------------------------------------------------------------------------------------------------


@PERSONAS
def test_nobody_but_the_owner_sends_to_a_familiar_chat_and_waha_is_never_called(como, pg, escena, persona, sin_waha):
    cliente = como(NO_DUENOS[persona])
    for chat_id in escena.familiares:
        cuerpo = {"texto": "Hola", "client_id": f"fuga-{persona}-{chat_id}"}
        respuesta = cliente.post(f"/api/whatsapp/chats/{chat_id}/mensajes", json=cuerpo)
        assert _negado(respuesta), respuesta.status_code
        _sin_rastro(respuesta)
    assert sin_waha == []
    assert pg.query(WhatsappEnvio).count() == 0


# --- #16-#21: the linker and its writes -------------------------------------------------------------------------------


@PERSONAS
def test_the_linker_lists_searches_and_counts_no_familiar_chat(como, escena, persona):
    cliente = como(NO_DUENOS[persona])
    for q in ("00000011", "Familiar Prueba", "1100000013"):
        respuesta = cliente.get("/api/whatsapp/numeros", params={"q": q, "limit": 50})
        assert respuesta.status_code in (200, 403)
        _sin_rastro(respuesta)
        if respuesta.status_code == 200:
            assert not {n["chat_id"] for n in respuesta.json()} & escena.familiares
    for estado in ("pendiente", "prospecto", "no_cliente", "interno"):
        respuesta = cliente.get("/api/whatsapp/numeros-para-vincular", params={"estado": estado, "limit": 200})
        assert respuesta.status_code in (200, 403)
        _sin_rastro(respuesta)
        if respuesta.status_code == 200:
            cuerpo = respuesta.json()
            assert not _ids(respuesta) & escena.familiares
            assert cuerpo["conteos"].get(estado, cuerpo["total"]) == cuerpo["total"] == len(cuerpo["items"])


@PERSONAS
def test_no_link_state_or_internal_label_is_written_on_a_familiar_chat(como, pg, escena, persona):
    cliente = como(NO_DUENOS[persona])
    antes = {
        c.id: (c.link_status, c.cust_id) for c in pg.query(WhatsappChat).filter(WhatsappChat.id.in_(escena.familiares))
    }
    for chat_id in escena.familiares:
        for respuesta in (
            cliente.post(f"/api/whatsapp/chats/{chat_id}/vincular", json={"cust_id": 100}),
            cliente.delete(f"/api/whatsapp/chats/{chat_id}/vinculo"),
            cliente.put(f"/api/whatsapp/chats/{chat_id}/estado", json={"estado": "prospecto"}),
            cliente.post(f"/api/whatsapp/chats/{chat_id}/interno", json={}),
        ):
            assert _negado(respuesta), (respuesta.request.method, respuesta.request.url, respuesta.status_code)
            _sin_rastro(respuesta)
    pg.expire_all()
    despues = {
        c.id: (c.link_status, c.cust_id) for c in pg.query(WhatsappChat).filter(WhatsappChat.id.in_(escena.familiares))
    }
    assert despues == antes
    assert pg.query(WhatsappNumeroInterno).count() == 1  # only the seeded one
    assert pg.query(Auditoria).count() == 0


# --- #23: grants -------------------------------------------------------------------------------------------------------


@PERSONAS
def test_the_grants_list_carries_no_familiar_chat_data(como, escena, persona):
    respuesta = como(NO_DUENOS[persona]).get("/api/whatsapp/accesos")
    assert respuesta.status_code in (200, 403)
    _sin_rastro(respuesta)


# --- #22: a customer's last contact (Métricas "Clientes" detail and MCP metricas_board_cliente_llamadas) ----------------


def test_a_customers_last_contact_never_comes_from_a_familiar_chat(pg, escena):
    # Customer 200's phone is the familiar number: 2 h ago on the seller line (familiar), 6 h ago on the shared line.
    datos = contacto_cliente.contacto(pg, 200, hoy=date.today())
    assert (datos.ultimo_contacto, datos.ultimo_contacto_canal) == (AHORA - 6 * H, "whatsapp")


# --- #27 and exports: no other way out ---------------------------------------------------------------------------------


def test_no_mcp_tool_or_mcp_read_exposes_the_whatsapp_endpoints():
    from app.mcp import lectura, tools

    assert not [t.name for t in tools.CATALOG if t.path.startswith("/api/whatsapp")]
    assert not [n for t in tools.CATALOG for n, p in t.companions.items() if p.startswith("/api/whatsapp")]
    assert not [k for k, e in lectura.LECTURA.items() if e.path.startswith("/api/whatsapp")]


# Modules allowed to read the WhatsApp chat/message tables: each one applies `visible`/`oculto_familiar` (or is the
# model, ingest, or the linker that the tests above pin). A new reader (an export, a report, an MCP helper) fails here
# until it is reviewed for familiar chats and added.
_LECTORES = {
    "app/scripts/reparar_clientes_faltantes.py",  # its undo keeps a customer that has a chat: only whether one exists
    "app/models/__init__.py",
    "app/models/whatsapp.py",
    "app/models/crm_oportunidades.py",  # CRM opportunities: a foreign key to the origin chat, reads no chat data
    "app/models/crm_clasificacion.py",  # CRM item classes: a foreign key to the chat, reads no chat data
    # a user's folders and flags: foreign keys to the chat, they read no chat data (the inbox filters through `visible`)
    "app/models/whatsapp_carpetas.py",
    "app/services/whatsapp_carpetas.py",
    "app/services/anura/contacto_cliente.py",
    # CRM daily activity: familiar and internal chats excluded, reads only a message's time and side
    "app/routers/whatsapp_bandeja.py",  # the inbox's cierre: reads the chat only after chat_legible (familiar out)
    "app/services/crm_clasificaciones.py",  # the shared cierre mark: the chat's last message times, after that check
    "app/services/whatsapp/auto_done.py",  # the automatic Listo: no user reads it, a familiar chat never takes one
    "app/services/crm_nuevos_clientes.py",  # CRM conversions: joins chats only to leave familiar ones out
    "app/services/crm_whatsapp_conversaciones.py",
    "app/services/whatsapp_accesos.py",
    # create the customer of a chat: reads its messages after the inbox's `chat` (visible), links through the linker
    "app/services/whatsapp_alta.py",
    "app/services/whatsapp_bandeja.py",
    "app/services/whatsapp/derivar.py",
    "app/services/whatsapp/edicion.py",  # edit of a sent text: only after mensaje_legible (visible)
    "app/services/whatsapp/envios.py",
    # the "Estado de WhatsApp" panel: only the line's newest timestamp, familiar chats left out (its own test)
    "app/services/whatsapp/estado.py",
    # a chat's products: its router reads the chat through `servicio.chat` first, so a familiar chat is a 404
    "app/services/whatsapp_productos.py",
    "app/services/whatsapp/reconcile.py",
    "app/services/whatsapp_vinculos.py",
    # the lines screen (F3): marks a chat only after `visible`; pre-load and audit read chat ids, never content
    "app/services/whatsapp_lineas.py",
    # the WAHA webhook: ingest only (a LID's stored phone, an ack), it answers nobody with chat data
    "app/models/text_variable.py",  # values changed in a chat: a foreign key to the chat, reads no chat data
    "app/models/whatsapp_unread.py",  # unread per user: a foreign key to the chat, reads no chat data
    "app/services/whatsapp/unread.py",  # counts only on chats its callers already found visible
    "app/services/whatsapp/webhook.py",
}
_NOMBRES = ("WhatsappChat", "WhatsappMessage", "WhatsappFamiliar", "whatsapp_chats", "whatsapp_messages")


def test_no_export_report_or_other_module_reads_the_whatsapp_chats():
    raiz = Path(__file__).resolve().parents[2]
    lectores = set()
    for archivo in (raiz / "app").rglob("*.py"):
        nombres = {
            n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else n.value
            for n in ast.walk(ast.parse(archivo.read_text()))
            if isinstance(n, (ast.Name, ast.Attribute)) or (isinstance(n, ast.Constant) and isinstance(n.value, str))
        }
        if any(
            nombre in _NOMBRES or (isinstance(nombre, str) and any(t in nombre for t in _NOMBRES[3:]))
            for nombre in nombres
        ):
            lectores.add(str(archivo.relative_to(raiz)))
    assert lectores <= _LECTORES, (
        f"new readers of the WhatsApp chats, review them for familiar chats: {lectores - _LECTORES}"
    )


@PERSONAS
def test_what_a_familiar_chat_offers_to_create_its_customer_is_only_for_the_owner(como, escena, persona):
    """`GET .../alta` reads the chat's messages for documents and emails."""
    for chat_id in escena.familiares:
        respuesta = como(NO_DUENOS[persona]).get(f"/api/whatsapp/chats/{chat_id}/alta")
        assert _negado(respuesta), f"{persona} read what chat {chat_id} offers: {respuesta.status_code}"
    assert como(DUENO).get(f"/api/whatsapp/chats/{escena.pendiente}/alta").status_code == 200


# --- notifications: ingest never tells anyone about a familiar message ---------------------------------------------------


def test_storing_a_familiar_message_notifies_nobody(pg, escena, monkeypatch):
    from app.services.whatsapp.messages import map_message
    from app.services.whatsapp.reconcile import store_messages

    avisos = []
    monkeypatch.setattr("app.services.wabot_client.send_to_owner", lambda mensaje: avisos.append(mensaje) or "ok")
    raw = {
        "id": "false_fuga_nuevo",
        "timestamp": int(AHORA.timestamp()),
        "_data": {"Info": {"Chat": f"{FAM_PENDIENTE}@c.us"}},
        "fromMe": False,
        "body": "texto familiar privado",
        "hasMedia": False,
    }
    store_messages(pg, escena.linea.id, [map_message(raw, {})])
    pg.commit()
    assert avisos == []


# --- the owner gets all of it --------------------------------------------------------------------------------------------


def test_the_owner_sees_and_answers_his_familiar_chats(como, pg, escena, monkeypatch):
    enviados = []
    sender = SimpleNamespace(
        session_info=lambda session: SesionWaha("WORKING", "5491100000860"),
        send_text=lambda *a, **k: enviados.append(a) or {"id": "true_fuga_resp", "timestamp": int(AHORA.timestamp())},
        close=lambda: None,
    )
    monkeypatch.setattr("app.services.whatsapp.envios._sender", lambda: sender)
    cliente = como(DUENO)

    lista = cliente.get("/api/whatsapp/chats", params={"limit": 100})
    assert escena.familiares <= _ids(lista)
    assert lista.json()["conteos"]["todos"] == lista.json()["total"] == len(lista.json()["items"])
    assert escena.pendiente in _ids(cliente.get("/api/whatsapp/chats", params={"q": "00000011"}))
    detalle = cliente.get(f"/api/whatsapp/chats/{escena.pendiente}")
    assert detalle.status_code == 200 and detalle.json()["chat"]["chat_id"] == escena.pendiente
    mensajes = cliente.get(f"/api/whatsapp/chats/{escena.pendiente}/mensajes")
    assert mensajes.status_code == 200 and "texto familiar privado" in mensajes.text
    chats = cliente.post("/api/whatsapp/chats/de-clientes", json={"cust_ids": [100]}).json()["chats"]
    assert chats == {"100": escena.vinculado}
    numeros = cliente.get("/api/whatsapp/numeros", params={"q": "00000011"}).json()
    # One row per number, never a familiar chat: the number shows by its General chat (it is never linked from his).
    assert [n["chat_id"] for n in numeros] == [escena.en_general]
    envio = cliente.post(
        f"/api/whatsapp/chats/{escena.pendiente}/mensajes", json={"texto": "Hola", "client_id": "fuga-dueno-1"}
    )
    assert envio.status_code == 201 and len(enviados) == 1


def test_a_new_line_owner_does_not_inherit_the_previous_owners_familiar_chats(como, pg, escena, sin_waha):
    """The line changes hands (owner 1 -> 6, same vendedor): the marks stay bound to 1, so the new owner reads none of
    those chats, by list, by id or by search, and the previous one no longer does either (#2568)."""
    escena.linea.owner_usuario_id = 6
    pg.commit()
    for usuario in (NO_DUENOS["mismo_vendedor"], DUENO):
        cliente = como(usuario)
        lista = cliente.get("/api/whatsapp/chats", params={"limit": 100})
        assert not escena.familiares & _ids(lista)
        _sin_rastro(lista)
        for chat_id in escena.familiares:
            respuesta = cliente.get(f"/api/whatsapp/chats/{chat_id}/mensajes")
            assert _negado(respuesta)
            _sin_rastro(respuesta)
        busqueda = cliente.get("/api/whatsapp/chats", params={"q": "texto familiar"})
        assert not escena.familiares & _ids(busqueda)


# --- W4: a chat handed off, then marked familiar by the line's owner ---------------------------------------------------


def test_a_chat_handed_off_then_marked_familiar_leaves_the_sellers_mine(pg, como, escena):
    """The admin (no GBP vendedor, so "míos" is only what was handed off to him) handed off the customer chat and the
    pending familiar's chat before the owner marked it familiar: "míos" keeps the customer chat only, its count is 1,
    and the familiar chat is a 404."""
    admin = NO_DUENOS["admin"]
    for n, chat_id in enumerate((escena.cliente, escena.pendiente)):
        envio = WhatsappEnvio(client_id=f"deriv-{n}", chat_id=chat_id, usuario_id=admin.id, texto="x", estado="enviado")
        pg.add(envio)
        pg.flush()
        pg.add(
            WhatsappDerivacion(chat_id=chat_id, usuario_id=admin.id, numero_destino="5491100000099", envio_id=envio.id)
        )
    pg.commit()
    cliente = como(admin)

    mios = cliente.get("/api/whatsapp/chats", params={"filtro": "mios", "limit": 100})
    assert mios.status_code == 200
    assert _ids(mios) == {escena.cliente}
    assert mios.json()["conteos"]["mios"] == 1
    _sin_rastro(mios)
    assert cliente.get(f"/api/whatsapp/chats/{escena.pendiente}").status_code == 404
