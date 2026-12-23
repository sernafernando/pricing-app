"""W4 (handoffs/whatsapp-vendedores-plan.md §2, owner L1: "si aprieta un botón le avise al cliente y le hable con su
whatsapp"): `POST /api/whatsapp/chats/{id}/derivar` sends the hand-off text from the line that received the chat,
through W1's send (same rules, idempotency, WORKING check, audit), and records a `whatsapp_derivaciones` row only
when it was sent. The seller's number comes from his legajo. Invented numbers and names."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.rrhh_empleado import RRHHEmpleado
from app.models.whatsapp import WhatsappDerivacion, WhatsappEnvio, WhatsappFamiliar, WhatsappPhone
from app.services.whatsapp import live
from tests.routers import test_whatsapp_envios as w1

# W1's fixtures (fake WAHA, the lines, a responder user, a linked customer) and constants, reused as they are.
waha, lineas, responder, cliente_de = w1.waha, w1.lineas, w1.responder, w1.cliente_de
ANA, BETO = w1.ANA, w1.BETO

DERIVAR = "/api/whatsapp/chats/{}/derivar"
VISTA = "/api/whatsapp/chats/{}/derivar/vista-previa"
CHATS = "/api/whatsapp/chats"


@pytest.fixture()
def legajo(db, active_user):
    """The user's legajo with his personal WhatsApp (`numero` None = none loaded)."""

    def crear(numero="+54 9 11 5555-0001"):
        emp = RRHHEmpleado(
            nombre="Beto",
            apellido="Ventas",
            dni="20111222",
            legajo="L-001",
            fecha_ingreso=date(2024, 1, 2),
            usuario_id=active_user.id,
            whatsapp=numero,
        )
        db.add(emp)
        db.commit()
        return emp

    return crear


def _derivar(client, headers, chat, client_id="d-0001-abcd", **extra):
    return client.post(DERIVAR.format(chat.id), headers=headers, json={"client_id": client_id, **extra})


TEXTO_SIN_NOMBRE = (
    "Hola, soy Beto Ventas de Gauss. Sigo tu consulta desde mi WhatsApp: https://wa.me/5491155550001. "
    "Si preferís, escribime ahí."
)


def test_sends_the_hand_off_from_the_receiving_line_and_records_it(
    client, auth_headers, lineas, responder, waha, legajo, db, active_user
):
    emp = legajo()
    chat = lineas["general"]
    r = _derivar(client, auth_headers, chat)
    assert r.status_code == 201, r.text
    assert waha["pedidos"] == [
        ("POST", "/api/sendText", {"session": "Ventas_Prueba", "chatId": chat.jid, "text": TEXTO_SIN_NOMBRE})
    ]
    body = r.json()
    assert body["mensaje"]["texto"] == TEXTO_SIN_NOMBRE
    assert (body["derivacion"]["usuario_id"], body["derivacion"]["vendedor"]) == (active_user.id, "Test User")
    d = db.query(WhatsappDerivacion).one()
    envio = db.query(WhatsappEnvio).one()
    assert (d.chat_id, d.usuario_id, d.empleado_id, d.numero_destino, d.envio_id, d.phone_destino_id) == (
        chat.id,
        active_user.id,
        emp.id,
        "5491155550001",
        envio.id,
        None,
    )
    tipos = {a.tipo_accion for a in db.query(Auditoria).all()}
    assert {TipoAccion.WHATSAPP_MENSAJE_ENVIADO, TipoAccion.WHATSAPP_CHAT_DERIVADO} <= tipos


def test_the_same_client_id_twice_sends_once_and_records_once(
    client, auth_headers, lineas, responder, waha, legajo, db
):
    legajo()
    primero = _derivar(client, auth_headers, lineas["general"])
    segundo = _derivar(client, auth_headers, lineas["general"])
    assert (primero.status_code, segundo.status_code) == (201, 200)
    assert segundo.json() == primero.json()
    assert len(waha["pedidos"]) == 1
    assert db.query(WhatsappDerivacion).count() == 1


@pytest.mark.parametrize("numero", [None, "no tengo"])
def test_without_a_number_in_the_legajo_nothing_is_sent(
    client, auth_headers, lineas, responder, waha, legajo, db, numero
):
    legajo(numero)
    r = _derivar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()) == (
        422,
        {"codigo": "sin_whatsapp_legajo", "detail": "Cargá tu WhatsApp en tu legajo"},
    )
    assert (waha["pedidos"], waha["estados"]) == ([], [])
    assert db.query(WhatsappEnvio).count() == 0


def test_without_a_legajo_nothing_is_sent(client, auth_headers, lineas, responder, waha):
    assert _derivar(client, auth_headers, lineas["general"]).status_code == 422
    assert waha["pedidos"] == []


def test_another_sellers_customer_asks_first(client, auth_headers, cliente_de, responder, waha, legajo, db):
    legajo()
    chat = cliente_de(ANA)
    r = _derivar(client, auth_headers, chat)
    assert r.status_code == 409 and r.json()["codigo"] == "cliente_de_otro_vendedor"
    assert waha["pedidos"] == [] and db.query(WhatsappEnvio).count() == 0
    assert _derivar(client, auth_headers, chat, confirmar_cliente_ajeno=True).status_code == 201
    assert db.query(WhatsappDerivacion).count() == 1
    auditoria = db.query(Auditoria).filter_by(tipo_accion=TipoAccion.WHATSAPP_CHAT_DERIVADO).one()
    assert auditoria.valores_nuevos["cliente_ajeno"] == "ANA VENTAS"  # whose customer he took, on the record


def test_the_owner_never_hands_off_his_own_familiar_chat(
    client, auth_headers, lineas, responder, waha, legajo, db, active_user
):
    """A familiar chat is family, not a customer: the branded hand-off text never goes to it, even from its owner."""
    legajo()
    chat = lineas["beto"]
    phone = db.get(WhatsappPhone, chat.phone_id)
    phone.owner_usuario_id = active_user.id
    db.add(WhatsappFamiliar(phone_id=phone.id, numero=chat.peer_phone, duenio_usuario_id=active_user.id))
    db.commit()
    for r in (client.get(VISTA.format(chat.id), headers=auth_headers), _derivar(client, auth_headers, chat)):
        assert (r.status_code, r.json()["codigo"]) == (409, "es_familiar")
    assert waha["pedidos"] == [] and db.query(WhatsappEnvio).count() == 0
    d = client.get(f"{CHATS}/{chat.id}", headers=auth_headers).json()
    assert d["familiar"] is True and d["derivar"] == {"puede": False, "motivo": "Es un chat familiar"}


@pytest.mark.parametrize("falla,codigo", [(400, 502), ("sesion", 409)])
def test_a_failed_send_records_no_hand_off(client, auth_headers, lineas, responder, waha, legajo, db, falla, codigo):
    legajo()
    if falla == "sesion":
        waha["sesion"] = "STOPPED"
    else:
        waha["falla"] = falla
    assert _derivar(client, auth_headers, lineas["general"]).status_code == codigo
    assert db.query(WhatsappDerivacion).count() == 0


@pytest.mark.parametrize("falla,status", [("timeout", 504), (500, 502)])
def test_an_uncertain_hand_off_is_recorded_as_uncertain_and_never_resent(
    client, auth_headers, lineas, responder, waha, legajo, db, falla, status
):
    """A hand-off that may have gone out is recorded (the chat is the user's, and the detail says it is uncertain),
    so a reopened composer does not send the customer a second text without the seller seeing the first."""
    legajo()
    chat = lineas["general"]
    if falla == "timeout":
        waha["timeout"] = True
    else:
        waha["falla"] = falla
    r = _derivar(client, auth_headers, chat)
    assert (r.status_code, r.json()["codigo"]) == (status, "envio_incierto")
    envio = db.query(WhatsappEnvio).one()
    assert envio.estado == "incierto" and db.query(WhatsappDerivacion).one().envio_id == envio.id
    waha["timeout"], waha["falla"] = False, None
    r = _derivar(client, auth_headers, chat)  # the same client_id: never resent, never recorded twice
    assert (r.status_code, r.json()["codigo"]) == (409, "envio_incierto")
    assert len(waha["pedidos"]) == 1 and db.query(WhatsappDerivacion).count() == 1
    d = client.get(f"{CHATS}/{chat.id}", headers=auth_headers).json()["derivacion"]
    assert d["incierta"] is True


def test_permission_and_line_rules_are_w1s(client, auth_headers, lineas, responder, waha, legajo):
    legajo()
    assert _derivar(client, auth_headers, lineas["test"]).status_code == 409
    assert _derivar(client, auth_headers, lineas["ana"]).status_code == 404
    assert waha["pedidos"] == []


def test_a_familiar_chat_is_never_handed_off_by_someone_else(client, auth_headers, lineas, responder, waha, legajo, db):
    """Familiar chats (whatsapp-familiar-plan): the general line has no owner, so its familiar chat is nobody's to read,
    preview or hand off; nothing reaches WAHA and no hand-off is recorded."""
    legajo()
    chat = lineas["general"]
    db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone))
    db.commit()
    assert client.get(VISTA.format(chat.id), headers=auth_headers).status_code == 404
    assert _derivar(client, auth_headers, chat).status_code == 404
    assert waha["pedidos"] == [] and db.query(WhatsappDerivacion).count() == 0


def test_needs_whatsapp_responder(client, auth_headers, lineas, rol_ventas, grant_permiso, waha, legajo):
    grant_permiso(rol_ventas, "whatsapp.ver")
    legajo()
    assert _derivar(client, auth_headers, lineas["general"]).status_code == 403
    assert client.get(VISTA.format(lineas["general"].id), headers=auth_headers).status_code == 403


def test_preview_is_the_exact_text_with_or_without_the_customers_name(
    client, auth_headers, lineas, cliente_de, responder, waha, legajo, db
):
    legajo()
    chat = lineas["beto"]
    assert client.get(VISTA.format(chat.id), headers=auth_headers).json() == {"texto": TEXTO_SIN_NOMBRE}
    chat.contact_name = "Martín"
    db.commit()
    texto = client.get(VISTA.format(chat.id), headers=auth_headers).json()["texto"]
    assert texto.startswith("Hola Martín, soy Beto Ventas de Gauss.")
    general = cliente_de(BETO)  # linked customer: his name wins over the contact's
    general.contact_name = "Otro"
    db.commit()
    texto = client.get(VISTA.format(general.id), headers=auth_headers).json()["texto"]
    assert texto.startswith("Hola FERRETERIA EL TALLER SRL, soy Beto Ventas de Gauss.")
    assert waha["pedidos"] == [] and waha["estados"] == []


def test_preview_without_a_number_is_422(client, auth_headers, lineas, responder, waha, legajo):
    legajo(None)
    r = client.get(VISTA.format(lineas["general"].id), headers=auth_headers)
    assert r.status_code == 422 and r.json()["codigo"] == "sin_whatsapp_legajo"


def test_chat_detail_says_whether_the_user_may_hand_off_and_the_latest_hand_off(
    client, auth_headers, lineas, responder, waha, legajo, active_user
):
    chat = lineas["general"]

    def detalle():
        return client.get(f"{CHATS}/{chat.id}", headers=auth_headers).json()

    assert detalle()["derivar"] == {"puede": False, "motivo": "Cargá tu WhatsApp en tu legajo"}
    assert detalle()["derivacion"] is None
    legajo()
    assert detalle()["derivar"] == {"puede": True, "motivo": None}
    _derivar(client, auth_headers, chat)
    d = detalle()["derivacion"]
    assert (d["usuario_id"], d["vendedor"]) == (active_user.id, "Test User") and d["fecha"]
    assert d["incierta"] is False
    assert waha["estados"] == ["/api/sessions/Ventas_Prueba"]  # only the send read it, never the detail


def test_mios_includes_the_chats_handed_off_to_the_user(
    client, auth_headers, lineas, responder, waha, legajo, active_user, db
):
    from app.core.security import get_password_hash
    from app.models.usuario import AuthProvider, RolUsuario, Usuario

    legajo()
    chat = lineas["general"]

    def mios():
        r = client.get(CHATS, params={"filtro": "mios"}, headers=auth_headers).json()
        return [i["chat_id"] for i in r["items"]], r["conteos"]["mios"]

    antes, _ = mios()
    assert chat.id not in antes
    assert _derivar(client, auth_headers, chat).status_code == 201
    ids, cuantos = mios()
    assert chat.id in ids and cuantos == len(ids)
    # Someone else's hand-off is not mine.
    otro = Usuario(
        username="otro",
        email="otro@example.com",
        nombre="Otro",
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(otro)
    db.flush()
    envio = WhatsappEnvio(client_id="d-otro-0001", chat_id=chat.id, usuario_id=otro.id, texto="x", estado="enviado")
    db.add(envio)
    db.flush()
    db.add(WhatsappDerivacion(chat_id=chat.id, usuario_id=otro.id, numero_destino="5491100000099", envio_id=envio.id))
    db.commit()
    assert chat.id not in mios()[0]


@pytest.mark.parametrize("libre", [{"estado": "baja"}, {"activo": False}])
def test_a_legajo_given_baja_or_deactivated_hands_off_to_nobody(
    client, auth_headers, lineas, responder, waha, legajo, db, libre
):
    """A legajo given baja frees its number (plan §3), which another legajo may then hold: its user, still active in
    Pricing, must not send the customer to that phone. Same answer as having no number; nothing is sent."""
    emp = legajo()
    for campo, valor in libre.items():
        setattr(emp, campo, valor)
    db.commit()
    r = _derivar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()["codigo"]) == (422, "sin_whatsapp_legajo")
    vista = client.get(VISTA.format(lineas["general"].id), headers=auth_headers)
    assert (vista.status_code, vista.json()["codigo"]) == (422, "sin_whatsapp_legajo")
    assert (waha["pedidos"], db.query(WhatsappEnvio).count()) == ([], 0)


def test_mine_stays_a_filter_on_a_line_without_hand_offs(
    client, auth_headers, lineas, responder, waha, legajo, active_user, rol_ventas, grant_permiso, db
):
    """A user with no GBP vendedor who handed a chat off keeps "Míos" on every line: 0 on a line with none of his
    hand-offs, never None (the filter would vanish when he switches lines)."""
    legajo()
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")
    assert _derivar(client, auth_headers, lineas["general"]).status_code == 201
    active_user.sm_id = None
    db.commit()

    def conteos(chat):
        r = client.get(CHATS, params={"phone_id": chat.phone_id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        return r.json()["conteos"]

    assert conteos(lineas["general"])["mios"] == 1
    assert (conteos(lineas["ana"])["mios"], conteos(lineas["ana"])["mios_sin_responder"]) == (0, 0)


def test_a_hand_off_tells_the_open_inboxes_once(client, auth_headers, lineas, responder, waha, legajo, db, monkeypatch):
    legajo()
    avisados: list = []
    monkeypatch.setattr(live, "publish_assigned", lambda db, ids: avisados.append(ids))
    chat = lineas["general"]
    assert _derivar(client, auth_headers, chat).status_code == 201
    assert _derivar(client, auth_headers, chat).status_code == 200  # the replay changes nothing
    assert avisados == [[chat.id]]
