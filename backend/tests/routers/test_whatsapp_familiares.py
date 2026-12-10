"""Familiar chats through the API (handoffs/whatsapp-familiar-plan.md F1; owner L10): the chat detail says whether the
chat is familiar and whether the user may mark familiares (he owns the line); a familiar chat is never linked to a
customer (409 `chat_familiar`), and for anyone but the line's owner it does not exist (404). Invented numbers."""

from __future__ import annotations

import pytest

from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappPhone

DETALLE = "/api/whatsapp/chats/{}"
VINCULAR = "/api/whatsapp/chats/{}/vincular"
FAMILIAR = "5491100000001"


@pytest.fixture()
def linea(db, active_user, rol_ventas, grant_permiso):
    """A line owned by the logged user with a familiar chat and a customer's chat; a line without an owner."""
    for codigo in ("whatsapp.ver", "whatsapp.vincular"):
        grant_permiso(rol_ventas, codigo)
    propia = WhatsappPhone(session="Vendedor_Prueba", label="Vendedor", owner_usuario_id=active_user.id, active=True)
    sin_duenio = WhatsappPhone(session="Ventas_Prueba", label="General", active=True)
    db.add_all([propia, sin_duenio])
    db.flush()
    chats = {}
    for clave, phone, numero in (
        ("familiar", propia, FAMILIAR),
        ("cliente", propia, "5491100000002"),
        ("general", sin_duenio, "5491100000003"),
    ):
        chats[clave] = WhatsappChat(
            phone_id=phone.id, chat_key=numero, jid=f"{numero}@c.us", peer_phone=numero, is_group=False
        )
        db.add(chats[clave])
    db.add(
        WhatsappFamiliar(
            phone_id=propia.id, numero=FAMILIAR, created_by=active_user.id, duenio_usuario_id=active_user.id
        )
    )
    db.commit()
    return propia, chats


def _detalle(client, headers, chat):
    r = client.get(DETALLE.format(chat.id), headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["familiar"], body["puede_marcar_familiar"]


def test_the_detail_tells_the_owner_which_chats_are_familiar_and_that_he_may_mark(client, auth_headers, linea):
    _, chats = linea
    assert _detalle(client, auth_headers, chats["familiar"]) == (True, True)
    assert _detalle(client, auth_headers, chats["cliente"]) == (False, True)
    assert _detalle(client, auth_headers, chats["general"]) == (False, False)  # a line without an owner


def test_a_familiar_chat_is_never_linked_to_a_customer(client, auth_headers, linea):
    _, chats = linea
    r = client.post(VINCULAR.format(chats["familiar"].id), json={"cust_id": 100}, headers=auth_headers)
    assert r.status_code == 409
    assert r.json() == {"codigo": "chat_familiar", "detail": "Es un chat familiar; no se vincula a clientes."}


def test_for_a_non_owner_the_familiar_chat_does_not_exist(client, auth_headers, linea, admin_user, db):
    propia, chats = linea
    propia.owner_usuario_id = admin_user.id
    db.commit()
    assert client.get(DETALLE.format(chats["familiar"].id), headers=auth_headers).status_code == 404
    r = client.post(VINCULAR.format(chats["familiar"].id), json={"cust_id": 100}, headers=auth_headers)
    assert r.status_code == 404
    assert _detalle(client, auth_headers, chats["cliente"]) == (False, False)
