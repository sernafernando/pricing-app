"""Unread messages per Pricing user (owner 23/12: "Dale"): each user has their own count on each chat, only from the
customer's messages; it starts at 0 the first time they open the inbox; seeing the chat clears it for them alone;
"marcar como no leído" leaves a mark without a number. WhatsApp is never told. Invented data."""

# ruff: noqa: F811 -- the shared fixtures are imported and re-named by the tests that use them
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.cliente_contacto import ClienteVendedor
from app.models.rol import Rol
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappAccesoCliente, WhatsappMessage
from app.models.whatsapp_unread import WhatsappUnreadStart
from app.services.whatsapp import live, unread
from app.services.whatsapp_accesos import lector_de
from app.services.whatsapp_bandeja import listar_organizado, unread_chats
from tests.routers.test_whatsapp_live import BETO, escena, gente, nuevo_usuario, ver  # noqa: F401 -- shared fixtures

CHATS = "/api/whatsapp/chats"
READ = "/api/whatsapp/chats/{}/read"
UNREAD = "/api/whatsapp/chats/{}/unread"


@pytest.fixture()
def avisos(monkeypatch) -> list:
    enviados: list = []
    monkeypatch.setattr(
        live, "sse_publish_any_process", lambda canal, data, usuario_id: enviados.append((canal, data, usuario_id))
    )
    return enviados


@pytest.fixture()
def llega(db):
    n = iter(range(1, 1000))

    def crear(chat, *, from_me: bool = False, hace: timedelta = timedelta(minutes=-1), **extra) -> WhatsappMessage:
        m = WhatsappMessage(
            waha_id=f"{chat.jid}_U{next(n)}",
            phone_id=chat.phone_id,
            chat_id=chat.id,
            from_me=from_me,
            ts=datetime.now(timezone.utc) - hace,
            body="hola",
            has_media=False,
            **extra,
        )
        db.add(m)
        db.flush()
        return m

    return crear


def _filas(client, headers) -> dict:
    r = client.get(CHATS, headers=headers)
    assert r.status_code == 200, r.text
    return {c["chat_id"]: (c["unread"], c["marked_unread"]) for c in r.json()["items"]}


def _de(db, usuario, chat) -> tuple:
    items = listar_organizado(
        db, phone_id=None, filtro=None, q=None, lector=lector_de(db, usuario), limit=100, offset=0
    )[0]
    [fila] = [c for c in items if c.chat_id == chat.id]
    return fila.unread, fila.marked_unread


def test_it_starts_at_zero_and_counts_only_what_the_customer_writes_after(client, auth_headers, ver, escena, llega, db):
    chat = escena["general"]
    llega(chat, hace=timedelta(days=2))
    assert _filas(client, auth_headers)[chat.id] == (0, False)  # the first time they open the inbox
    llega(chat)
    llega(chat)
    llega(chat, from_me=True)
    llega(chat, revoked_at=datetime.now(timezone.utc))
    llega(chat, hace=timedelta(days=30))  # an old message stored now (the history of a line, a late poll)
    assert _filas(client, auth_headers)[chat.id] == (2, False)
    assert db.query(WhatsappUnreadStart).count() == 1  # the start never moves


def test_the_number_stops_at_100(client, auth_headers, ver, escena, llega):
    _filas(client, auth_headers)
    for _ in range(103):
        llega(escena["general"])
    assert _filas(client, auth_headers)[escena["general"].id] == (100, False)


def test_seeing_the_chat_clears_it_up_to_the_message_seen_and_only_for_that_user(
    client, auth_headers, ver, gente, escena, llega, db, avisos
):
    chat, otro = escena["general"], gente["comun"]
    _filas(client, auth_headers)
    unread.ensure_start(db, otro.id)
    primero, segundo = llega(chat), llega(chat)
    assert _de(db, otro, chat) == (2, False)

    r = client.put(READ.format(chat.id), json={"message_id": primero.id}, headers=auth_headers)
    assert r.status_code == 204, r.text
    assert _filas(client, auth_headers)[chat.id] == (1, False)  # the second arrived after what was seen
    client.put(READ.format(chat.id), json={"message_id": segundo.id}, headers=auth_headers)
    client.put(READ.format(chat.id), json={"message_id": primero.id}, headers=auth_headers)  # late: never goes back
    assert _filas(client, auth_headers)[chat.id] == (0, False)
    assert _de(db, otro, chat) == (2, False)


def test_a_message_id_not_stored_yet_never_hides_the_ones_to_come(client, auth_headers, ver, escena, llega):
    chat = escena["general"]
    _filas(client, auth_headers)
    llega(chat)
    assert client.put(READ.format(chat.id), json={"message_id": 10**15}, headers=auth_headers).status_code == 204
    assert _filas(client, auth_headers)[chat.id] == (0, False)
    llega(chat)
    assert _filas(client, auth_headers)[chat.id] == (1, False)


def test_marked_as_unread_shows_the_mark_until_the_chat_is_seen_again(
    client, auth_headers, ver, gente, escena, llega, db
):
    chat = escena["general"]
    _filas(client, auth_headers)
    m = llega(chat)
    client.put(READ.format(chat.id), json={"message_id": m.id}, headers=auth_headers)
    assert client.put(UNREAD.format(chat.id), headers=auth_headers).status_code == 204
    assert _filas(client, auth_headers)[chat.id] == (0, True)
    assert _de(db, gente["comun"], chat)[1] is False
    client.put(READ.format(chat.id), json={"message_id": m.id}, headers=auth_headers)
    assert _filas(client, auth_headers)[chat.id] == (0, False)


def test_the_other_tabs_of_that_user_are_told_and_nobody_else_and_a_repeat_is_silent(
    client, auth_headers, ver, active_user, escena, llega, avisos
):
    chat = escena["general"]
    m = llega(chat)
    for _ in range(2):
        client.put(READ.format(chat.id), json={"message_id": m.id}, headers=auth_headers)
    esperado = {"chats": [{"chat_id": chat.id, "message_ids": [], "new": True}]}
    assert avisos == [(live.CHANNEL, esperado, active_user.id)]
    client.put(UNREAD.format(chat.id), headers=auth_headers)
    client.put(UNREAD.format(chat.id), headers=auth_headers)
    assert avisos == [(live.CHANNEL, esperado, active_user.id)] * 2


def test_the_event_says_which_tab_did_it_so_that_one_skips_it(client, auth_headers, ver, escena, llega, avisos):
    chat = escena["general"]
    m = llega(chat)
    client.put(READ.format(chat.id), params={"origin": "tab1"}, json={"message_id": m.id}, headers=auth_headers)
    client.put(UNREAD.format(chat.id), params={"origin": "tab2"}, headers=auth_headers)
    assert [data["origin"] for _, data, _ in avisos] == ["tab1", "tab2"]
    r = client.put(UNREAD.format(chat.id), params={"origin": "a b" * 30}, headers=auth_headers)
    assert r.status_code == 422


def test_a_chat_the_user_may_not_read_is_404_and_bad_input_is_422(client, auth_headers, ver, escena, avisos):
    for nombre in ("de_beto", "familiar", "grupo"):
        assert (
            client.put(READ.format(escena[nombre].id), json={"message_id": 1}, headers=auth_headers).status_code == 404
        )
        assert client.put(UNREAD.format(escena[nombre].id), headers=auth_headers).status_code == 404
    for cuerpo in ({}, {"message_id": 0}, {"message_id": "x"}):
        assert client.put(READ.format(escena["general"].id), json=cuerpo, headers=auth_headers).status_code == 422
    assert avisos == []


def test_without_the_permission_it_is_403(client, auth_headers, escena):
    assert client.put(UNREAD.format(escena["general"].id), headers=auth_headers).status_code == 403


# --- the top bar's WhatsApp icon (owner 23/12) ------------------------------------------------------------------------

UNREAD_CHATS = "/api/whatsapp/unread-chats"


def _aviso(client, headers, **params) -> dict:
    r = client.get(UNREAD_CHATS, params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_top_bar_gets_the_chats_with_unread_messages_newest_first(client, auth_headers, ver, escena, llega, db):
    general, vinculado = escena["general"], escena["de_beto"]
    vinculado.phone_id = general.phone_id  # a second chat this user reads
    db.flush()
    assert _aviso(client, auth_headers) == {"available": True, "mine": 0, "shared": 0, "chats": []}  # it starts at 0
    m = llega(general)
    llega(general)
    llega(vinculado)
    vinculado.last_message_at = general.last_message_at + timedelta(minutes=5)
    db.flush()
    cuerpo = _aviso(client, auth_headers)
    assert (cuerpo["mine"], cuerpo["shared"]) == (0, 2)
    assert [(c["chat_id"], c["unread"]) for c in cuerpo["chats"]] == [(vinculado.id, 1), (general.id, 2)]
    assert cuerpo["chats"][1]["ultimo"]["texto"] == "hola"
    assert [c["chat_id"] for c in _aviso(client, auth_headers, limit=1)["chats"]] == [vinculado.id]
    assert _aviso(client, auth_headers, limit=1)["shared"] == 2
    client.put(READ.format(general.id), json={"message_id": m.id + 1}, headers=auth_headers)
    assert _aviso(client, auth_headers)["shared"] == 1
    client.put(UNREAD.format(general.id), headers=auth_headers)  # marked by hand: unread too
    assert _aviso(client, auth_headers)["shared"] == 2


def test_the_top_bar_leaves_out_what_the_user_may_not_read_and_familiar_chats_also_for_their_owner(
    db, gente, escena, llega
):
    beto, comun = gente["beto"], gente["comun"]
    for usuario in (beto, comun):
        unread.ensure_start(db, usuario.id)
    for nombre in ("general", "de_beto", "familiar", "grupo", "apagada", "prueba"):
        llega(escena[nombre])

    def ve(usuario) -> set:
        return {c.chat_id for c in unread_chats(db, lector_de(db, usuario), limit=20)[3]}

    assert ve(beto) == {escena["general"].id, escena["de_beto"].id}
    assert ve(comun) == {escena["general"].id}


def test_the_top_bar_says_when_the_user_has_no_line(client, auth_headers, ver):
    assert _aviso(client, auth_headers) == {"available": False, "mine": 0, "shared": 0, "chats": []}


def test_the_top_bar_needs_the_permission(client, auth_headers, escena):
    assert client.get(UNREAD_CHATS, headers=auth_headers).status_code == 403


def _reparto(db, usuario) -> tuple:
    """(mine, shared, chat ids of the panel)"""
    _, mine, shared, chats = unread_chats(db, lector_de(db, usuario), limit=20)
    return mine, shared, {c.chat_id for c in chats}


def test_mine_and_shared_never_count_the_same_chat(db, gente, escena, llega):
    """Owner 23/12: "uno para el tuyo y otro para las compartidas"."""
    general, own = escena["general"], escena["de_beto"]
    for nombre in ("beto", "comun", "gerente"):
        unread.ensure_start(db, gente[nombre].id)
    llega(general)
    llega(own)
    assert _reparto(db, gente["beto"]) == (1, 1, {general.id, own.id})  # his line, and the unassigned one
    assert _reparto(db, gente["comun"]) == (0, 1, {general.id})
    # Reads every line: another seller's own line is not a shared one.
    assert _reparto(db, gente["gerente"]) == (0, 1, {general.id})

    general.cust_id, general.link_status = 200, "vinculado"
    db.add(ClienteVendedor(cust_id=200, sm_id=BETO))
    db.flush()
    assert _reparto(db, gente["beto"]) == (2, 0, {general.id, own.id})  # his customer on the shared line
    assert _reparto(db, gente["comun"]) == (0, 1, {general.id})  # another seller's

    db.add(ClienteVendedor(cust_id=own.cust_id, sm_id=BETO + 1))  # another seller's customer, on his own line
    db.flush()
    assert _reparto(db, gente["beto"])[:2] == (2, 0)


def test_a_change_of_seller_is_told_to_who_reads_the_chat(db, gente, escena, avisos):
    general, own = escena["general"], escena["de_beto"]
    live.publish_assigned(db, [general.id, own.id])
    por_usuario = {u: [c["chat_id"] for c in data["chats"]] for _, data, u in avisos}
    assert por_usuario[gente["beto"].id] == sorted([general.id, own.id])
    assert por_usuario[gente["comun"].id] == [general.id]
    assert gente["sin_permiso"].id not in por_usuario
    assert avisos[0][:2] == (
        live.CHANNEL,
        {"chats": [{"chat_id": c, "message_ids": [], "new": True} for c in por_usuario[avisos[0][2]]]},
    )
    avisos.clear()
    live.publish_assigned(db, [])
    assert avisos == []


def test_covering_a_colleague_counts_in_shared_while_the_access_lasts(db, gente, escena, llega):
    """Owner 23/12: whoever has temporary access to a colleague's customers gets those chats in the blue count."""
    own, now = escena["de_beto"], datetime.now(timezone.utc)
    covering, expired = gente["prestado"], gente["vencido"]
    for usuario in (covering, expired):
        unread.ensure_start(db, usuario.id)
    llega(own)
    access = db.query(WhatsappAccesoCliente).filter_by(usuario_id=covering.id).one()
    access.desde, access.hasta = now + timedelta(hours=1), now + timedelta(hours=3)
    db.flush()

    def at(usuario, hours: int) -> tuple:
        lector = lector_de(db, usuario)
        _, mine, shared, chats = unread_chats(db, lector, limit=20, ahora=now + timedelta(hours=hours))
        return mine, shared, [c.chat_id for c in chats]

    assert at(covering, 0) == (0, 0, [])  # not started
    assert at(covering, 2) == (0, 1, [own.id])
    assert at(covering, 4) == (0, 0, [])  # over
    assert at(expired, 2) == (0, 0, [])

    access.hasta = None
    db.add(ClienteVendedor(cust_id=own.cust_id, sm_id=77))
    covering.sm_id = 77
    db.flush()
    assert at(covering, 2) == (1, 0, [own.id])  # their own customer: mine, never both
    access.revocado_at = now
    db.flush()
    assert at(covering, 2) == (0, 0, [])


def test_who_gets_or_loses_an_access_is_told_at_once_with_no_chat_named(
    client, auth_headers, ver, grant_permiso, rol_ventas, db, gente, escena, avisos
):
    grant_permiso(rol_ventas, "whatsapp.config")
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO"))
    db.flush()
    quien = gente["comun"]
    grant_permiso(db.get(Rol, quien.rol_id), "whatsapp.responder")
    datos = {"usuario_id": quien.id, "cust_id": 100, "phone_id": escena["de_beto"].phone_id}
    r = client.post("/api/whatsapp/accesos", json=datos, headers=auth_headers)
    assert r.status_code == 201, r.text
    told = (live.CHANNEL, {"resync": True}, quien.id)
    # And the line's own seller: what waits for an answer moved between the two.
    sellers = [(live.CHANNEL, {"resync": True}, gente[k].id) for k in ("beto", "beto_bis", "sin_permiso")]
    assert sorted(avisos, key=lambda a: a[2]) == sorted([told, *sellers], key=lambda a: a[2])
    url = f"/api/whatsapp/accesos/{r.json()['id']}"
    assert client.delete(url, headers=auth_headers).status_code == 204
    assert sorted(avisos, key=lambda a: a[2]) == sorted([told, *sellers] * 2, key=lambda a: a[2])
    assert client.delete(url, headers=auth_headers).status_code == 409
    assert len(avisos) == 8
