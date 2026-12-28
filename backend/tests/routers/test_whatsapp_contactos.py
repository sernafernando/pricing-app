"""Share a contact from the WhatsApp inbox (owner 28/12), and read the cards that arrive.

- `GET /api/whatsapp/chats/{id}/contactos`: the contacts of the phone of the chat's line, asked to WAHA each time
  and never stored. Only for who may answer that chat, and only while the line's own phone is connected.
- `POST /api/whatsapp/chats/{id}/contactos`: one or several of them, as contact cards. The name is the phone's, never the
  browser's. W1's rules, replay and refusals.
- A familiar number of the line is offered only to the line's owner. A phone never reaches the audit nor the logs.

WAHA is a fake behind httpx.MockTransport. Invented numbers and names."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import httpx
import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappFamiliar, WhatsappMessage, WhatsappPhone

URL = "/api/whatsapp/chats/{}/contactos"
MENSAJES = "/api/whatsapp/chats/{}/mensajes"
BETO, ANA = 31, 30
PROPIO = "5491100000860"
DIEGO, DEPOSITO, FAMILIAR = "5491100000355", "5491100000211", "5491100000777"
# Rows as WAHA (GOWS) gives them (read on 28/12): `id`, `name` ("" unless saved in the phone, only on `@c.us` ids) and
# `pushname`; most are `@lid`, whose phone comes from the LID map or is not known.
AGENDA = [
    {"id": f"{DIEGO}@c.us", "name": "Diego Técnico", "pushname": "dieguito"},
    {"id": "100000000000211@lid", "name": "", "pushname": "depo"},
    {"id": f"{DEPOSITO}@c.us", "name": "Depósito\nDemo", "pushname": ""},
    {"id": f"{FAMILIAR}@c.us", "name": "Familiar Demo", "pushname": ""},
    {"id": "5491100000640@c.us", "name": "", "pushname": "Perfil Demo"},
    {"id": "5491100000999@c.us", "name": "", "pushname": ""},
    {"id": "100000000000355@lid", "name": "", "pushname": "dieguito"},
    {"id": "100000000000888@lid", "name": "", "pushname": "Sin teléfono conocido"},
    {"id": "120363000000000201@g.us", "name": "Un grupo", "pushname": ""},
]
LIDS = [
    {"lid": "100000000000211@lid", "pn": f"{DEPOSITO}@c.us"},
    {"lid": "100000000000355@lid", "pn": f"{DIEGO}@c.us"},
]


@pytest.fixture()
def waha(monkeypatch):
    """`pedidos`: every POST; `leidos`: every GET path; `falla`: the status the send answers; `conectado`: whose phone."""
    from app.core.config import settings
    from app.services.whatsapp import envios

    estado = {"pedidos": [], "leidos": [], "falla": None, "conectado": PROPIO, "sesion": "WORKING", "agenda": AGENDA}
    estado["no_leen"] = {}  # GET path ending -> the status it answers, or None: no answer

    def responder(request: httpx.Request) -> httpx.Response:
        ruta = request.url.path
        if request.method == "GET":
            estado["leidos"].append(ruta)
            for fin, status in estado["no_leen"].items():
                if ruta.endswith(fin):
                    if status is None:
                        raise httpx.ReadTimeout("lento", request=request)
                    return httpx.Response(status, json={"error": "boom"})
            if ruta == "/api/contacts/all":
                return httpx.Response(200, json=estado["agenda"])
            if ruta.endswith("/lids"):
                return httpx.Response(200, json=LIDS)
            return httpx.Response(200, json={"status": estado["sesion"], "me": {"id": f"{estado['conectado']}@c.us"}})
        cuerpo = json.loads(request.content)
        estado["pedidos"].append((ruta, cuerpo))
        if estado["falla"]:
            return httpx.Response(estado["falla"], json={"error": "boom"})
        ahora = int(datetime.now(timezone.utc).timestamp())
        return httpx.Response(201, json={"id": f"true_{cuerpo['chatId']}_E1", "timestamp": ahora, "ack": 1})

    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(envios, "_transporte", lambda: httpx.MockTransport(responder))
    return estado


@pytest.fixture()
def lineas(db, active_user, rol_ventas, grant_permiso):
    """A chat on the shared line, on the user's (Beto) and on a colleague's."""
    grant_permiso(rol_ventas, "whatsapp.ver")
    grant_permiso(rol_ventas, "whatsapp.responder")
    active_user.sm_id = BETO
    chats = {}
    for i, (clave, sm_id) in enumerate([("general", None), ("beto", BETO), ("ana", ANA)]):
        phone = WhatsappPhone(session=f"{clave}_prueba", label=clave, sm_id=sm_id, active=True, numero=PROPIO)
        db.add(phone)
        db.flush()
        peer = f"549110000010{i}"
        chats[clave] = WhatsappChat(
            phone_id=phone.id, chat_key=peer, jid=f"{peer}@c.us", peer_phone=peer, is_group=False
        )
        db.add(chats[clave])
    db.commit()
    return chats


def _enviar(client, headers, chat, telefonos=(DIEGO,), client_id="c-0001-abcd", **extra):
    cuerpo = {"telefonos": list(telefonos), "client_id": client_id, **extra}
    return client.post(URL.format(chat.id), headers=headers, json=cuerpo)


# --- the list ---


def test_the_contacts_of_the_chats_line_with_a_phone_and_a_name_once_each_the_saved_name_first(
    client, auth_headers, lineas, waha
):
    r = client.get(URL.format(lineas["general"].id), headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "linea": "general",
        "items": [
            {"nombre": "Depósito Demo", "telefono": DEPOSITO},
            {"nombre": "Diego Técnico", "telefono": DIEGO},
            {"nombre": "Familiar Demo", "telefono": FAMILIAR},
            {"nombre": "Perfil Demo", "telefono": "5491100000640"},
        ],
    }
    assert r.headers["cache-control"] == "no-store"
    assert waha["pedidos"] == []


def test_a_familiar_is_offered_only_to_the_owner_of_the_line(
    client, auth_headers, lineas, waha, db, active_user, admin_user
):
    phone = db.get(WhatsappPhone, lineas["beto"].phone_id)
    marca = WhatsappFamiliar(phone_id=phone.id, numero=FAMILIAR, duenio_usuario_id=admin_user.id)
    phone.owner_usuario_id = admin_user.id
    db.add(marca)
    db.commit()

    def ofrecido() -> bool:
        items = client.get(URL.format(lineas["beto"].id), headers=auth_headers).json()["items"]
        return FAMILIAR in {c["telefono"] for c in items}

    assert not ofrecido()
    assert _enviar(client, auth_headers, lineas["beto"], [FAMILIAR]).status_code == 422
    phone.owner_usuario_id = active_user.id  # the mark is still the previous owner's
    db.commit()
    assert not ofrecido()
    marca.duenio_usuario_id = active_user.id
    db.commit()
    assert ofrecido()
    assert waha["pedidos"] == []


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_only_who_may_answer_the_chat(client, auth_headers, lineas, waha, db, rol_ventas, grant_permiso, metodo):
    cuerpo = {"json": {"telefonos": [DIEGO], "client_id": "c-0001-abcd"}} if metodo == "post" else {}
    pedir = getattr(client, metodo)
    assert pedir(URL.format(lineas["ana"].id), headers=auth_headers, **cuerpo).status_code == 404
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")  # reads it, does not write from it
    assert pedir(URL.format(lineas["ana"].id), headers=auth_headers, **cuerpo).status_code == 403
    assert waha["leidos"] == waha["pedidos"] == []


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_without_the_permission_to_answer(client, auth_headers, db, waha, rol_ventas, grant_permiso, metodo):
    grant_permiso(rol_ventas, "whatsapp.ver")
    cuerpo = {"json": {"telefonos": [DIEGO], "client_id": "c-0001-abcd"}} if metodo == "post" else {}
    assert getattr(client, metodo)(URL.format(1), headers=auth_headers, **cuerpo).status_code == 403


@pytest.mark.parametrize("cambio", [{"conectado": "5491100000666"}, {"sesion": "FAILED"}])
def test_another_phone_connected_or_a_line_down_reads_no_contacts(client, auth_headers, lineas, waha, cambio):
    waha.update(cambio)
    r = client.get(URL.format(lineas["general"].id), headers=auth_headers)
    assert r.status_code == 409 and "contactos" in r.json()["detail"]
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 409
    assert "/api/contacts/all" not in waha["leidos"] and waha["pedidos"] == []


def test_a_line_without_its_number_reads_no_contacts_and_says_where_to_write_it(client, auth_headers, db, lineas, waha):
    """Also with a phone connected: its number is never taken from it."""
    chat = lineas["general"]
    db.get(WhatsappPhone, chat.phone_id).numero = None
    db.commit()
    r = client.get(URL.format(chat.id), headers=auth_headers)
    assert r.status_code == 409 and "Vincular celular" in r.json()["detail"]
    assert _enviar(client, auth_headers, chat).status_code == 409
    assert "/api/contacts/all" not in waha["leidos"] and waha["pedidos"] == []
    assert db.query(WhatsappPhone.numero).filter_by(id=chat.phone_id).scalar() is None


@pytest.mark.parametrize("metodo", ["get", "post"])
@pytest.mark.parametrize("status,responde", [(500, 502), (None, 504)])
def test_contacts_that_cannot_be_read_say_so_and_send_nothing(
    client, auth_headers, lineas, waha, db, metodo, status, responde
):
    waha["no_leen"] = {"/contacts/all": status}
    cuerpo = {"json": {"telefonos": [DIEGO], "client_id": "c-0001-abcd"}} if metodo == "post" else {}
    r = getattr(client, metodo)(URL.format(lineas["general"].id), headers=auth_headers, **cuerpo)
    assert (r.status_code, "codigo" in r.json()) == (responde, False)
    assert waha["pedidos"] == [] and db.query(WhatsappEnvio).count() == 0


def test_the_lid_map_is_read_for_the_list_and_for_a_send_only_when_it_is_needed(client, auth_headers, lineas, waha):
    waha["agenda"] = [*AGENDA, {"id": "100000000000640@lid", "name": "", "pushname": "Solo por LID"}]
    waha["no_leen"] = {"/lids": 500}
    chat = lineas["general"]
    assert client.get(URL.format(chat.id), headers=auth_headers).status_code == 502  # never a list cut in silence
    assert _enviar(client, auth_headers, chat, [DIEGO]).status_code == 201
    assert _enviar(client, auth_headers, chat, ["5491100000641"], client_id="c-0002-abcd").status_code == 502


# --- sending ---


def test_the_cards_go_out_with_the_phones_names_and_show_in_the_chat(client, auth_headers, lineas, waha):
    chat = lineas["general"]
    r = _enviar(client, auth_headers, chat, [DIEGO, DEPOSITO, DIEGO])
    assert r.status_code == 201, r.text
    ((ruta, cuerpo),) = waha["pedidos"]
    assert ruta == "/api/sendContactVcard"
    assert cuerpo == {
        "session": "general_prueba",
        "chatId": chat.jid,
        "contacts": [
            {"fullName": "Diego Técnico", "phoneNumber": f"+{DIEGO}", "whatsappId": DIEGO},
            {"fullName": "Depósito Demo", "phoneNumber": f"+{DEPOSITO}", "whatsappId": DEPOSITO},
        ],
    }
    esperado = [
        {"nombre": "Diego Técnico", "telefonos": [DIEGO]},
        {"nombre": "Depósito Demo", "telefonos": [DEPOSITO]},
    ]
    assert r.json()["contactos"] == esperado and r.json()["tipo"] == "contactsArrayMessage"
    assert r.json()["editable_hasta"] is None
    (visto,) = client.get(MENSAJES.format(chat.id), headers=auth_headers).json()["items"]
    assert visto["contactos"] == esperado and visto["enviado_por"]


def test_the_quote_goes_along(client, auth_headers, lineas, waha, db):
    chat = lineas["general"]
    citado = WhatsappMessage(
        waha_id="false_x_Q",
        phone_id=chat.phone_id,
        chat_id=chat.id,
        ts=datetime.now(timezone.utc),
        from_me=False,
        has_media=False,
        kind="contactMessage",
        contactos=[{"nombre": "Compras Demo", "telefonos": []}],
    )
    db.add(citado)
    db.commit()
    r = _enviar(client, auth_headers, chat, cita_id=citado.id)
    assert r.status_code == 201, r.text
    assert waha["pedidos"][0][1]["reply_to"] == "false_x_Q"
    assert r.json()["cita"]["texto"] == "Contacto: Compras Demo"


def test_a_number_that_is_not_in_the_phone_sends_nothing(client, auth_headers, lineas, waha, db):
    r = _enviar(client, auth_headers, lineas["general"], [DIEGO, "5491100000999"])
    assert r.status_code == 422 and "5491100000999" not in r.text
    assert waha["pedidos"] == [] and db.query(WhatsappEnvio).count() == 0


@pytest.mark.parametrize("telefonos", [[], ["hola"], [str(5491100000000 + i) for i in range(21)]])
def test_an_impossible_choice_is_refused(client, auth_headers, lineas, waha, telefonos):
    assert _enviar(client, auth_headers, lineas["general"], telefonos).status_code == 422
    assert waha["leidos"] == []


def test_a_retry_never_sends_twice_nor_asks_for_the_contacts_again(client, auth_headers, lineas, waha):
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201
    waha["leidos"].clear()
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 200
    assert _enviar(client, auth_headers, lineas["general"], [DEPOSITO]).status_code == 409
    assert len(waha["pedidos"]) == 1 and waha["leidos"] == []


def test_no_clear_answer_is_uncertain_and_never_resent(client, auth_headers, lineas, waha):
    waha["falla"] = 500
    for _ in range(2):
        assert _enviar(client, auth_headers, lineas["general"]).json()["codigo"] == "envio_incierto"
    assert len(waha["pedidos"]) == 1


def test_another_sellers_customer_asks_first(client, auth_headers, lineas, waha, monkeypatch):
    from app.services.whatsapp import envios

    monkeypatch.setattr(envios, "cliente_de_otro_vendedor", lambda *a, **k: "Ana Demo")
    r = _enviar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()["codigo"]) == (409, "cliente_de_otro_vendedor")
    assert waha["pedidos"] == waha["leidos"] == []
    assert _enviar(client, auth_headers, lineas["general"], confirmar_cliente_ajeno=True).status_code == 201


def test_the_audit_says_how_many_and_no_phone_nor_name_leaves_the_chat(
    client, auth_headers, lineas, waha, db, caplog, monkeypatch
):
    from app.services.whatsapp import envios

    with caplog.at_level(logging.DEBUG):
        assert _enviar(client, auth_headers, lineas["general"]).status_code == 201
        client.get(URL.format(lineas["general"].id), headers=auth_headers)

        def rompe(*_a, **_k):
            raise RuntimeError(f"INSERT ... {DIEGO} Diego Técnico")

        monkeypatch.setattr(envios, "_guardar_mensaje", rompe)
        assert _enviar(client, auth_headers, lineas["general"], client_id="c-0002-abcd").status_code == 202
        waha["falla"] = 500
        _enviar(client, auth_headers, lineas["general"], client_id="c-0003-abcd")
    filas = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_ENVIADO).all()
    assert [f.valores_nuevos["contactos"] for f in filas] == [1, 1]
    guardado = json.dumps([f.valores_nuevos for f in filas]) + "".join(e.error or "" for e in db.query(WhatsappEnvio))
    # SQL echo of the bound values is the test database's own logger, off in production
    registros = " ".join(r.getMessage() for r in caplog.records if not r.name.startswith("sqlalchemy"))
    for dato in (DIEGO, "Diego"):
        assert dato not in guardado and dato not in registros


# --- received ---


def test_a_deleted_card_shows_no_contact(client, auth_headers, lineas, waha, db):
    chat = lineas["general"]
    ahora = datetime.now(timezone.utc)
    db.add(
        WhatsappMessage(
            waha_id="false_x_B",
            phone_id=chat.phone_id,
            chat_id=chat.id,
            ts=ahora,
            from_me=False,
            has_media=False,
            kind="contactMessage",
            contactos=[{"nombre": "Compras Demo", "telefonos": ["0800"]}],
            revoked_at=ahora,
        )
    )
    db.commit()
    (visto,) = client.get(MENSAJES.format(chat.id), headers=auth_headers).json()["items"]
    assert visto["eliminado"] is True and visto["contactos"] is None
