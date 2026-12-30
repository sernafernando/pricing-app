# ruff: noqa: F811 - the imported fixtures are the tests' arguments
"""Lending WhatsApp chats (owner 30/12: "también contesta o la opción de contestarlo con otra línea", "Daniela puede",
"prestar el acceso a la línea"): a customer's chats or a seller's whole line, for a colleague to read and answer.

Beto (the user) covers Ana. One test per action: read, send, attach, forward, edit, "Listo", contacts; each of them
closed again when the loan ends, has not started or is read-only. WAHA is a fake behind httpx.MockTransport. Invented
numbers and names."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.tb_customer import TBCustomer
from app.models.permiso import Permiso, UsuarioPermisoOverride
from app.models.tb_salesman import TBSalesman
from app.models.usuario import Usuario
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappPhone,
)
from tests.routers.test_whatsapp_envios import ANA, BETO, lineas, responder  # noqa: F401 - fixtures

API = "/api/whatsapp"
ACCESOS = f"{API}/accesos"
PROPIO = "5491100000860"
CONTACTO = "5491100000355"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
ACCIONES = ("text", "file", "forward", "edit", "done", "contacts", "contact_list")


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _hoy():
    return datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()


@pytest.fixture()
def waha(monkeypatch, tmp_path):
    """`salidas`: (session, recipient) of everything that would have reached WhatsApp."""
    from app.core.config import settings
    from app.services import whatsapp_media
    from app.services.whatsapp import envios

    estado = {"salidas": [], "falla": None}

    def contestar(request: httpx.Request) -> httpx.Response:
        ruta = request.url.path
        if request.method == "GET":
            if ruta == "/api/contacts/all":
                return httpx.Response(200, json=[{"id": f"{CONTACTO}@c.us", "name": "Diego Técnico", "pushname": ""}])
            if ruta.endswith("/lids"):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json={"status": "WORKING", "me": {"id": f"{PROPIO}@c.us"}})
        cuerpo = json.loads(request.content)
        partes = ruta.split("/")
        salida = (cuerpo.get("session") or partes[2], cuerpo.get("chatId") or partes[4].replace("%40", "@"))
        estado["salidas"].append(salida)
        if estado["falla"]:
            return httpx.Response(estado["falla"], json={"error": "boom"})
        n = len(estado["salidas"])
        return httpx.Response(
            201, json={"id": f"true_{salida[1]}_{salida[0]}{n}", "timestamp": int(_ahora().timestamp()), "ack": 1}
        )

    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(envios, "_transporte", lambda: httpx.MockTransport(contestar))
    assert whatsapp_media  # the file cache is the test's own folder
    return estado


@pytest.fixture()
def ana(db, lineas) -> WhatsappChat:
    """Ana's chat with customer 100, with a message of the customer and a text just sent from Ana's phone."""
    chat = lineas["ana"]
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="CLIENTE UNO"))
    chat.cust_id, chat.link_status = 100, "vinculado"
    for i, (de_mi, texto) in enumerate([(False, "Hola, ¿tenés stock?"), (True, "Quedan 8")]):
        db.add(
            WhatsappMessage(
                waha_id=f"{'true' if de_mi else 'false'}_{chat.jid}_ANA{i}",
                phone_id=chat.phone_id,
                chat_id=chat.id,
                from_me=de_mi,
                ts=_ahora() - timedelta(minutes=5 - i),
                kind="conversation",
                body=texto,
                has_media=False,
            )
        )
    chat.last_message_at = chat.last_outbound_at = _ahora() - timedelta(minutes=4)
    chat.last_inbound_at = _ahora() - timedelta(minutes=5)
    db.commit()
    return chat


@pytest.fixture()
def prestar(db, active_user, ana):
    """Lend Ana's chat (or her line) to the user, straight in the table."""

    def _prestar(linea_entera=False, **cambios):
        datos = {"puede_responder": True, "desde": _ahora() - timedelta(days=1), "motivo": "Vacaciones", **cambios}
        acceso = WhatsappAccesoCliente(
            usuario_id=datos.pop("usuario_id", active_user.id),
            cust_id=None if linea_entera else 100,
            phone_id=ana.phone_id,
            **datos,
        )
        db.add(acceso)
        db.commit()
        return acceso

    return _prestar


def _mensaje(db, chat, de_mi) -> int:
    return db.query(WhatsappMessage.id).filter_by(chat_id=chat.id, from_me=de_mi).scalar()


def _hacer(accion, client, headers, db, chat, sufijo="1"):
    url, cid = f"{API}/chats/{chat.id}", f"c-{accion}-{sufijo}-0001"
    if accion == "text":
        return client.post(f"{url}/mensajes", json={"texto": "Hola", "client_id": cid}, headers=headers)
    if accion == "file":
        archivo = {"archivo": ("foto.png", PNG, "image/png")}
        return client.post(f"{url}/adjuntos", files=archivo, data={"client_id": cid}, headers=headers)
    if accion == "forward":
        cuerpo = {"chat_ids": [chat.id], "client_id": cid}
        origen = db.query(WhatsappMessage.id).filter_by(body="De la general").scalar()
        return client.post(f"{API}/mensajes/{origen}/reenviar", json=cuerpo, headers=headers)
    if accion == "edit":
        return client.put(f"{API}/mensajes/{_mensaje(db, chat, True)}", json={"texto": "Quedan 7"}, headers=headers)
    if accion == "done":
        return client.put(f"{url}/cierre", json={"tipo": "no_correspondia"}, headers=headers)
    if accion == "contacts":
        return client.post(f"{url}/contactos", json={"telefonos": [CONTACTO], "client_id": cid}, headers=headers)
    return client.get(f"{url}/contactos", headers=headers)


def _estado(accion, r) -> int:
    """The answer's status; a forward answers 200 with one result per chat."""
    if accion == "forward" and r.status_code == 200:
        [uno] = r.json()["resultados"]
        return 201 if uno.get("mensaje") else uno["status"]
    return r.status_code


@pytest.fixture()
def en_la_general(db, lineas):
    """A message everybody reads, to forward."""
    chat = lineas["general"]
    db.add(
        WhatsappMessage(
            waha_id=f"false_{chat.jid}_GRAL",
            phone_id=chat.phone_id,
            chat_id=chat.id,
            from_me=False,
            ts=_ahora() - timedelta(days=1),
            kind="conversation",
            body="De la general",
            has_media=False,
        )
    )
    db.commit()


def _lista(client, headers) -> dict:
    r = client.get(f"{API}/chats", headers=headers)
    assert r.status_code == 200, r.text
    return {c["chat_id"]: c for c in r.json()["items"]}


# --- Reads and answers ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("linea_entera", [False, True])
def test_whoever_covers_reads_the_chat(client, auth_headers, responder, ana, prestar, linea_entera):
    assert ana.id not in _lista(client, auth_headers)
    assert client.get(f"{API}/chats/{ana.id}/mensajes", headers=auth_headers).status_code == 404
    prestar(linea_entera)
    assert ana.id in _lista(client, auth_headers)
    r = client.get(f"{API}/chats/{ana.id}/mensajes", headers=auth_headers)
    assert [m["texto"] for m in r.json()["items"]] == ["Hola, ¿tenés stock?", "Quedan 8"]


@pytest.mark.parametrize("linea_entera", [False, True])
@pytest.mark.parametrize("accion", ACCIONES)
def test_whoever_covers_does_every_action_from_the_lent_line(
    client, auth_headers, responder, en_la_general, ana, prestar, waha, db, accion, linea_entera
):
    prestar(linea_entera)
    r = _hacer(accion, client, auth_headers, db, ana)
    if accion.startswith("contact") and not linea_entera:
        # The phone's contacts are the seller's other customers: not lent with one of them.
        assert r.status_code == 403 and "solo a este cliente" in r.text
        assert waha["salidas"] == []
        return
    assert _estado(accion, r) in (200, 201), r.text
    assert waha["salidas"] == ([] if accion in ("done", "contact_list") else [("Ana_Prueba", ana.jid)])


CERRADOS = {
    "not_lent": None,
    "expired": {"hasta": -1},
    "not_started": {"desde": 1},
    "removed": {"revocado_at": -1},
    "read_only": {"puede_responder": False},
}


@pytest.mark.parametrize("estado", CERRADOS)
@pytest.mark.parametrize("accion", ACCIONES)
def test_without_a_live_loan_to_answer_no_action_is_allowed(
    client, auth_headers, responder, en_la_general, ana, prestar, waha, db, accion, estado
):
    if estado != "not_lent":
        cambios = {
            k: _ahora() + timedelta(hours=v) if v in (1, -1) and k != "puede_responder" else v
            for k, v in CERRADOS[estado].items()
        }
        prestar(True, **cambios)
    r = _hacer(accion, client, auth_headers, db, ana)
    assert _estado(accion, r) == (403 if estado == "read_only" else 404), r.text
    assert waha["salidas"] == [] and db.query(WhatsappEnvio).count() == 0
    assert (ana.id in _lista(client, auth_headers)) is (estado == "read_only")


def test_a_loan_of_one_customer_opens_no_other_chat_of_the_line(
    client, auth_headers, responder, ana, prestar, waha, db
):
    otro = WhatsappChat(
        phone_id=ana.phone_id,
        chat_key="5491100000071",
        jid="5491100000071@c.us",
        peer_phone="5491100000071",
        is_group=False,
    )
    db.add(otro)
    db.commit()
    prestar()
    assert otro.id not in _lista(client, auth_headers)
    assert _hacer("text", client, auth_headers, db, otro).status_code == 404
    # The whole line brings it, linked or not, however new.
    prestar(True)
    assert otro.id in _lista(client, auth_headers)
    assert _hacer("text", client, auth_headers, db, otro).status_code == 201
    assert waha["salidas"] == [("Ana_Prueba", otro.jid)]


def test_a_familiar_chat_is_never_lent_and_one_marked_meanwhile_is_cut(
    client, auth_headers, responder, ana, prestar, waha, db
):
    prestar(True)
    assert _hacer("text", client, auth_headers, db, ana).status_code == 201
    db.add(WhatsappFamiliar(phone_id=ana.phone_id, numero=ana.peer_phone))
    db.commit()
    assert ana.id not in _lista(client, auth_headers)
    assert client.get(f"{API}/chats/{ana.id}/mensajes", headers=auth_headers).status_code == 404
    assert _hacer("text", client, auth_headers, db, ana, "2").status_code == 404
    assert len(waha["salidas"]) == 1


def test_the_hand_off_to_ones_own_whatsapp_is_not_part_of_covering(
    client, auth_headers, responder, ana, prestar, waha, db
):
    prestar(True)
    r = client.post(f"{API}/chats/{ana.id}/derivar", json={"client_id": "c-derivar-0001"}, headers=auth_headers)
    assert r.status_code == 403, r.text
    assert client.get(f"{API}/chats/{ana.id}", headers=auth_headers).json()["derivar"]["puede"] is False
    assert waha["salidas"] == []


def test_each_message_keeps_who_wrote_it_and_the_audit_the_loan(
    client, auth_headers, responder, ana, prestar, waha, db, active_user
):
    acceso = prestar()
    r = _hacer("text", client, auth_headers, db, ana)
    assert r.json()["enviado_por"] == {"usuario_id": active_user.id, "nombre": active_user.nombre}
    assert r.json()["via_linea"] is None
    [fila] = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_ENVIADO)
    assert (fila.usuario_id, fila.entidad_id, fila.valores_nuevos["prestamo_id"]) == (active_user.id, ana.id, acceso.id)


# --- By another line --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("linea_entera", [False, True])
@pytest.mark.parametrize("accion", ["text", "file", "forward", "contacts"])
@pytest.mark.parametrize("por", ["general", "beto"])
def test_answering_by_another_line_leaves_from_it_to_the_same_customer(
    client,
    auth_headers,
    responder,
    en_la_general,
    lineas,
    ana,
    prestar,
    waha,
    db,
    accion,
    por,
    linea_entera,
    active_user,
):
    linea = db.get(WhatsappPhone, lineas[por].phone_id)
    prestar(linea_entera, responder_phone_id=linea.id)
    r = _hacer(accion, client, auth_headers, db, ana)
    assert _estado(accion, r) == 201, r.text
    assert waha["salidas"] == [(linea.session, ana.jid)]
    # Stored once, in that line's own chat with the customer (where the answer will come in).
    envio = db.query(WhatsappEnvio).one()
    assert (envio.chat_id, envio.via_phone_id, envio.usuario_id) == (ana.id, linea.id, active_user.id)
    m = db.get(WhatsappMessage, envio.mensaje_id)
    destino = db.get(WhatsappChat, m.chat_id)
    assert (destino.phone_id, destino.peer_phone, m.phone_id) == (linea.id, ana.peer_phone, linea.id)
    # Both chats show it: the lent one says by which line.
    for chat_id, via in ((ana.id, linea.label), (destino.id, None)):
        items = client.get(f"{API}/chats/{chat_id}/mensajes", headers=auth_headers).json()["items"]
        assert items[-1]["id"] == m.id
        assert items[-1]["via_linea"] == via
        assert items[-1]["enviado_por"]["usuario_id"] == active_user.id


def test_the_seller_sees_on_return_what_was_answered_by_another_line_and_its_file(
    client, auth_headers, responder, lineas, ana, prestar, waha, db, active_user
):
    acceso = prestar(responder_phone_id=lineas["beto"].phone_id)
    assert _hacer("text", client, auth_headers, db, ana).status_code == 201
    assert _hacer("file", client, auth_headers, db, ana).status_code == 201
    propio = db.query(WhatsappMessage).filter_by(has_media=True).one()
    acceso.revocado_at = _ahora()
    active_user.sm_id = ANA  # the same session, now as the line's seller: she does not read Beto's line
    db.commit()
    assert client.get(f"{API}/chats/{propio.chat_id}", headers=auth_headers).status_code == 404
    r = client.get(f"{API}/chats/{ana.id}/mensajes", headers=auth_headers).json()
    assert [m["via_linea"] for m in r["items"]] == [None, None, "Beto", "Beto"]
    assert r["items"][-1]["enviado_por"]["nombre"] == active_user.nombre
    media = client.get(f"{API}/mensajes/{propio.id}/media", headers=auth_headers)
    assert (media.status_code, media.content) == (200, PNG)
    # Theirs to read, not to change: it is on a line she may not write on.
    texto = db.query(WhatsappMessage).filter_by(body="Hola", from_me=True).one()
    assert client.put(f"{API}/mensajes/{texto.id}", json={"texto": "x"}, headers=auth_headers).status_code == 404


def test_a_page_and_the_live_read_bring_what_left_by_another_line(
    client, auth_headers, responder, lineas, ana, prestar, waha, db
):
    prestar(responder_phone_id=lineas["beto"].phone_id)
    enviado = _hacer("text", client, auth_headers, db, ana).json()["id"]
    url = f"{API}/chats/{ana.id}/mensajes"

    def ids(**params):
        return [m["id"] for m in client.get(url, params=params, headers=auth_headers).json()["items"]]

    assert ids(message_ids=str(enviado)) == [enviado]
    assert ids(after_id=enviado - 1) == [enviado]
    assert ids(limit=1) == [enviado]
    assert enviado not in ids(antes_de=enviado) and len(ids(antes_de=enviado)) == 2


def test_the_lent_line_itself_is_not_written_when_the_loan_answers_by_another(
    client, auth_headers, responder, lineas, ana, prestar, waha, db
):
    prestar(responder_phone_id=lineas["beto"].phone_id)
    assert _hacer("edit", client, auth_headers, db, ana).status_code == 403
    cita = {"texto": "Sí", "client_id": "c-cita-0001", "cita_id": _mensaje(db, ana, False)}
    r = client.post(f"{API}/chats/{ana.id}/mensajes", json=cita, headers=auth_headers)
    assert r.status_code == 422 and "otra línea" in r.text
    assert waha["salidas"] == []
    # "Listo" writes to nobody: it stays the covering seller's to set.
    assert _hacer("done", client, auth_headers, db, ana).status_code == 200


@pytest.mark.parametrize("motivo", ["inactive", "not_theirs", "familiar"])
@pytest.mark.parametrize("accion", ["text", "file", "forward", "contacts"])
def test_without_a_valid_line_nothing_is_sent_and_it_says_why(
    client, auth_headers, responder, en_la_general, lineas, ana, prestar, waha, db, active_user, accion, motivo
):
    linea = db.get(WhatsappPhone, lineas["beto"].phone_id)
    prestar(responder_phone_id=linea.id)
    if motivo == "inactive":
        linea.active = False
    elif motivo == "not_theirs":
        active_user.sm_id = None
    else:
        db.add(WhatsappFamiliar(phone_id=linea.id, numero=ana.peer_phone))
    db.commit()
    r = _hacer(accion, client, auth_headers, db, ana)
    assert _estado(accion, r) == 409 and "Beto" in r.text, r.text
    assert "amiliar" not in r.text
    assert waha["salidas"] == [] and db.query(WhatsappEnvio).count() == 0
    detalle = client.get(f"{API}/chats/{ana.id}", headers=auth_headers).json()
    assert detalle["puede_responder"] is False and "Beto" in detalle["prestamo"]["problema"]


def test_a_refused_send_by_another_line_leaves_no_empty_chat_and_retries(
    client, auth_headers, responder, lineas, ana, prestar, waha, db
):
    antes = db.query(WhatsappChat).count()
    prestar(responder_phone_id=lineas["beto"].phone_id)
    waha["falla"] = 400
    assert _hacer("text", client, auth_headers, db, ana).status_code == 502
    assert db.query(WhatsappChat).count() == antes
    waha["falla"] = None
    assert _hacer("text", client, auth_headers, db, ana).status_code == 201
    assert _hacer("text", client, auth_headers, db, ana).status_code == 200  # the replay sends nothing
    assert len(waha["salidas"]) == 2 and db.query(WhatsappChat).count() == antes + 1


def test_the_customers_own_loan_wins_over_the_whole_lines(
    client, auth_headers, responder, lineas, ana, prestar, waha, db
):
    prestar(True)
    prestar(responder_phone_id=lineas["general"].phone_id)
    assert _hacer("text", client, auth_headers, db, ana).status_code == 201
    assert waha["salidas"] == [("Ventas_Prueba", ana.jid)]


# --- What the screen is told -------------------------------------------------------------------------------------------


def test_the_chat_says_who_lent_it_until_when_and_from_which_number_it_answers(
    client, auth_headers, responder, lineas, ana, prestar, db, active_user
):
    db.add(TBSalesman(comp_id=1, sm_id=ANA, sm_name="ANA VENTAS"))
    hasta = _ahora() + timedelta(days=3)
    acceso = prestar(hasta=hasta, otorgado_por=active_user.id, responder_phone_id=lineas["beto"].phone_id)
    detalle = client.get(f"{API}/chats/{ana.id}", headers=auth_headers).json()
    prestamo = detalle["prestamo"]
    assert detalle["puede_responder"] is True and detalle["puede_prestar"] is False
    assert (prestamo["id"], prestamo["linea_entera"], prestamo["otorgado_por"]) == (
        acceso.id,
        False,
        active_user.nombre,
    )
    assert (prestamo["responde"], prestamo["responde_linea"], prestamo["responde_numero"]) == (True, "Beto", PROPIO)
    assert prestamo["hasta"] is not None and prestamo["problema"] is None
    fila = _lista(client, auth_headers)
    assert (fila[ana.id]["prestado_de"], fila[lineas["general"].id]["prestado_de"]) == ("ANA VENTAS", None)
    assert fila[ana.id]["prestado"] is True and fila[ana.id]["prestado_hasta"] is not None
    assert fila[lineas["general"].id]["prestado"] is False
    general = client.get(f"{API}/chats/{lineas['general'].id}", headers=auth_headers).json()
    assert general["prestamo"] is None and general["puede_prestar"] is False


def test_a_read_only_loan_stays_read_only(client, auth_headers, responder, ana, db, active_user):
    # A row as the ones stored before loans could answer.
    db.add(WhatsappAccesoCliente(usuario_id=active_user.id, cust_id=100, phone_id=ana.phone_id, desde=_ahora()))
    db.commit()
    detalle = client.get(f"{API}/chats/{ana.id}", headers=auth_headers).json()
    assert (detalle["puede_responder"], detalle["prestamo"]["responde"]) == (False, False)


# --- Who lends --------------------------------------------------------------------------------------------------------


@pytest.fixture()
def colega(db, rol_ventas) -> Usuario:
    """Another seller, with no line of their own, who may read and answer WhatsApp."""
    usuario = Usuario(
        username="colega", nombre="Colega", rol_id=rol_ventas.id, activo=True, password_hash="x", sm_id=77
    )
    db.add(usuario)
    db.commit()
    return usuario


@pytest.fixture()
def presta(rol_ventas, grant_permiso, db) -> None:
    """The permission that only lends (the user keeps being Beto)."""
    grant_permiso(rol_ventas, "whatsapp.prestar")
    db.commit()


def _pedido(usuario, chat, **cambios) -> dict:
    return {"usuario_id": usuario.id, "alcance": "cliente", "cust_id": 100, "phone_id": chat.phone_id, **cambios}


def _linea(usuario, chat, **cambios) -> dict:
    return {"usuario_id": usuario.id, "alcance": "linea", "phone_id": chat.phone_id, **cambios}


def test_the_lending_permission_lends_any_sellers_chats_and_nothing_else(
    client, auth_headers, responder, presta, ana, colega, waha, db
):
    r = client.post(ACCESOS, json=_pedido(colega, ana, motivo="Vacaciones"), headers=auth_headers)
    assert r.status_code == 201, r.text
    creado = r.json()
    assert (creado["cliente"], creado["linea"], creado["responde"], creado["estado"]) == (
        "CLIENTE UNO",
        "Ana",
        True,
        "activo",
    )
    entera = client.post(ACCESOS, json=_linea(colega, ana), headers=auth_headers)
    assert entera.status_code == 201 and entera.json()["cust_id"] is None
    assert len(client.get(ACCESOS, headers=auth_headers).json()) == 2
    # It neither opens the chat nor writes, nor configures the lines.
    assert _hacer("text", client, auth_headers, db, ana).status_code == 404
    assert client.get(f"{API}/lineas", headers=auth_headers).status_code == 403
    assert client.delete(f"{ACCESOS}/{creado['id']}", headers=auth_headers).status_code == 204
    assert waha["salidas"] == []


def test_the_lending_permission_never_lends_to_oneself(client, auth_headers, responder, presta, ana, active_user, db):
    for pedido in (_pedido(active_user, ana), _linea(active_user, ana)):
        assert client.post(ACCESOS, json=pedido, headers=auth_headers).status_code == 403
    assert db.query(WhatsappAccesoCliente).count() == 0


def test_whoever_covers_cannot_lend_take_away_nor_configure(client, auth_headers, responder, ana, prestar, colega, db):
    acceso = prestar(True)
    for pedido in (_pedido(colega, ana), _linea(colega, ana)):
        assert client.post(ACCESOS, json=pedido, headers=auth_headers).status_code == 403
    assert client.delete(f"{ACCESOS}/{acceso.id}", headers=auth_headers).status_code == 403
    assert client.get(f"{API}/lineas", headers=auth_headers).status_code == 403
    assert client.get(f"{API}/chats/{ana.id}", headers=auth_headers).json()["puede_prestar"] is False


def test_the_seller_lends_their_own_line_only(client, auth_headers, responder, lineas, ana, colega):
    assert client.post(ACCESOS, json=_linea(colega, lineas["beto"]), headers=auth_headers).status_code == 201
    assert client.post(ACCESOS, json=_linea(colega, ana), headers=auth_headers).status_code == 403
    assert client.get(f"{API}/chats/{lineas['beto'].id}", headers=auth_headers).json()["puede_prestar"] is True


def test_the_other_line_must_be_one_the_receiver_may_write_on(
    client, auth_headers, responder, presta, lineas, ana, colega
):
    def pedir(clave):
        pedido = _pedido(colega, ana, responder_phone_id=lineas[clave].phone_id)
        return client.post(ACCESOS, json=pedido, headers=auth_headers).status_code

    # Beto's, the lent one, inactive and the test session: none is the receiver's to write on.
    assert [pedir(c) for c in ("beto", "ana", "apagado", "test")] == [422, 422, 422, 422]
    assert pedir("general") == 201


def test_a_loan_needs_a_scope_that_fits_and_someone_who_may_answer(
    client, auth_headers, responder, presta, lineas, ana, colega, active_user, db
):
    def pedir(datos):
        return client.post(ACCESOS, json=datos, headers=auth_headers).status_code

    sin_cliente = _pedido(colega, ana)
    del sin_cliente["cust_id"]
    assert pedir(sin_cliente) == 422  # never the whole line by leaving the customer out
    assert pedir(_linea(colega, ana, cust_id=100)) == 422
    assert pedir(_linea(colega, lineas["general"])) == 422
    assert pedir(_linea(colega, lineas["apagado"])) == 422
    active_user.sm_id = None
    colega.sm_id = ANA
    db.commit()
    assert pedir(_pedido(colega, ana)) == 422  # their own line


def test_dates_are_whole_days_and_a_future_loan_waits_and_is_never_replaced(
    client, auth_headers, responder, presta, ana, colega, db
):
    manana, despues = _hoy() + timedelta(days=1), _hoy() + timedelta(days=5)

    def pedir(**fechas):
        pedido = _linea(colega, ana, **{k: v.isoformat() for k, v in fechas.items()})
        return client.post(ACCESOS, json=pedido, headers=auth_headers)

    assert pedir(hasta=_hoy() - timedelta(days=1)).status_code == 422
    assert pedir(desde=_hoy() - timedelta(days=1)).status_code == 422
    assert pedir(desde=despues, hasta=manana).status_code == 422
    r = pedir(desde=manana, hasta=despues)
    assert r.status_code == 201 and r.json()["estado"] == "por_empezar"
    acceso = db.get(WhatsappAccesoCliente, r.json()["id"])
    zona = ZoneInfo("America/Argentina/Buenos_Aires")
    desde, hasta = (x.replace(tzinfo=x.tzinfo or timezone.utc).astimezone(zona) for x in (acceso.desde, acceso.hasta))
    assert (desde.date(), desde.hour, hasta.date(), hasta.hour) == (manana, 0, despues, 23)  # the last day counts whole
    assert pedir().status_code == 409  # quitting it first is explicit
    db.refresh(acceso)
    assert acceso.revocado_at is None
    assert [a["id"] for a in client.get(ACCESOS, headers=auth_headers).json()] == [acceso.id]


def test_a_loan_ending_today_is_live_and_an_expired_one_makes_room(
    client, auth_headers, responder, presta, ana, colega, db
):
    vencido = WhatsappAccesoCliente(
        usuario_id=colega.id,
        phone_id=ana.phone_id,
        desde=_ahora() - timedelta(days=9),
        hasta=_ahora() - timedelta(days=2),
    )
    db.add(vencido)
    db.commit()
    r = client.post(ACCESOS, json=_linea(colega, ana, hasta=_hoy().isoformat()), headers=auth_headers)
    assert r.status_code == 201 and r.json()["estado"] == "activo"
    db.refresh(vencido)
    assert vencido.revocado_at is not None


def test_the_options_are_the_lines_one_may_lend_and_who_may_answer_with_what(
    client, auth_headers, responder, lineas, ana, colega, db, rol_ventas, grant_permiso
):
    r = client.get(f"{ACCESOS}/opciones", headers=auth_headers).json()
    assert [x["linea"] for x in r["lineas"]] == ["Beto"]
    [persona] = r["personas"]  # never oneself
    assert (persona["usuario_id"], persona["nombre"], persona["puede_responder"]) == (colega.id, "Colega", True)
    assert [x["linea"] for x in persona["responder_con"]] == ["General"]
    grant_permiso(rol_ventas, "whatsapp.prestar")
    colega.sm_id = ANA
    db.commit()
    r = client.get(f"{ACCESOS}/opciones", headers=auth_headers).json()
    assert [x["linea"] for x in r["lineas"]] == ["Beto", "Ana"]
    assert [x["linea"] for x in r["personas"][0]["responder_con"]] == ["General", "Ana"]


def test_who_lends_nothing_learns_no_ones_name(client, auth_headers, responder, ana, colega, active_user, db):
    active_user.sm_id = None
    db.commit()
    assert client.get(f"{ACCESOS}/opciones", headers=auth_headers).json() == {"lineas": [], "personas": []}


def test_a_lent_line_is_audited_on_the_line(client, auth_headers, responder, presta, ana, colega, db):
    r = client.post(ACCESOS, json=_linea(colega, ana), headers=auth_headers)
    assert client.delete(f"{ACCESOS}/{r.json()['id']}", headers=auth_headers).status_code == 204
    filas = db.query(Auditoria).order_by(Auditoria.id).all()
    tipos = [TipoAccion.WHATSAPP_ACCESO_OTORGADO, TipoAccion.WHATSAPP_ACCESO_REVOCADO]
    assert [f.tipo_accion for f in filas] == tipos
    assert {(f.entidad_tipo, f.entidad_id, f.item_id) for f in filas} == {("whatsapp_linea", ana.phone_id, None)}


def test_marking_a_familiar_tells_the_open_screens_of_who_covers(
    client, auth_headers, responder, lineas, colega, db, active_user, monkeypatch
):
    from app.services.whatsapp import live

    avisos = []
    monkeypatch.setattr(
        live, "sse_publish_any_process", lambda canal, datos, usuario_id: avisos.append((datos, usuario_id))
    )
    propia = lineas["beto"]
    db.get(WhatsappPhone, propia.phone_id).owner_usuario_id = active_user.id
    db.add(WhatsappAccesoCliente(usuario_id=colega.id, phone_id=propia.phone_id, desde=_ahora() - timedelta(days=1)))
    db.commit()
    assert client.post(f"{API}/chats/{propia.id}/familiar", headers=auth_headers).status_code == 200
    assert avisos == [({"resync": True}, colega.id)]


# --- Who it waits for (owner 30/12: "2 sí / 3 sí, y no debería computarse durante ese periodo") -----------------------


@pytest.fixture()
def esperando(db, ana):
    """Ana's customer has waited for an answer for two hours."""
    ana.last_message_at = ana.last_inbound_at = _ahora() - timedelta(hours=2)
    ana.last_outbound_at = _ahora() - timedelta(hours=3)
    db.commit()
    return ana


def _ve(db, usuario) -> dict:
    """What a user's inbox counts, and since when each chat waits."""
    from app.services import whatsapp_bandeja as bandeja
    from app.services.whatsapp_accesos import lector_de

    lector = lector_de(db, usuario)
    datos = dict(phone_id=None, filtro=None, q=None, lector=lector, limit=50, offset=0)
    items, _, conteos, _, carpetas = bandeja.listar_organizado(db, **datos)
    filtrados, *_ = bandeja.listar_chats(db, **{**datos, "filtro": "sin_responder"})
    return {
        "desde": {c.chat_id: c.sin_responder_desde for c in items},
        "filtro": {c.chat_id for c in filtrados},
        "mis_pendientes": conteos["mios_sin_responder"],
        "bandeja": sum(getattr(c, "sin_responder") for c in carpetas),
    }


@pytest.fixture()
def vendedora(db, ana, active_user):
    """Ana herself, the seller of the line."""
    ella = db.query(Usuario).filter(Usuario.sm_id == ANA).first()
    if ella is None:
        ella = Usuario(
            username="ana_prueba", nombre="Ana", rol_id=active_user.rol_id, sm_id=ANA, activo=True, password_hash="x"
        )
        db.add(ella)
        db.commit()
    return ella


@pytest.mark.parametrize("linea_entera", [False, True])
def test_a_lent_chat_waits_for_who_covers_and_not_for_the_seller(
    db, responder, active_user, vendedora, esperando, prestar, linea_entera
):
    antes = _ve(db, vendedora)
    assert esperando.id in antes["filtro"] and antes["desde"][esperando.id] is not None
    pendientes = _ve(db, active_user)["mis_pendientes"] or 0

    prestar(linea_entera)
    ella, cubre = _ve(db, vendedora), _ve(db, active_user)
    assert esperando.id in ella["desde"] and ella["desde"][esperando.id] is None  # she reads it; it does not count
    assert esperando.id not in ella["filtro"]
    assert (ella["mis_pendientes"], ella["bandeja"]) == (antes["mis_pendientes"] - 1, antes["bandeja"] - 1)
    assert esperando.id in cubre["filtro"] and cubre["mis_pendientes"] == pendientes + 1


@pytest.mark.parametrize(
    "caso", ["read_only", "not_started", "deactivated", "lost_permission", "answering_line_off", "familiar"]
)
def test_a_loan_nobody_can_answer_leaves_it_waiting_for_the_seller(
    db, responder, active_user, vendedora, esperando, prestar, lineas, caso
):
    """No pending chat is left with nobody."""
    cambios = {
        "read_only": {"puede_responder": False},
        "not_started": {"desde": _ahora() + timedelta(days=1)},
        "answering_line_off": {"responder_phone_id": lineas["general"].phone_id},
    }
    prestar(True, **cambios.get(caso, {}))
    if caso == "deactivated":
        active_user.activo = False
    elif caso == "lost_permission":
        permiso = db.query(Permiso).filter_by(codigo="whatsapp.responder").one()
        db.add(UsuarioPermisoOverride(usuario_id=active_user.id, permiso_id=permiso.id, concedido=False))
    elif caso == "answering_line_off":
        db.get(WhatsappPhone, lineas["general"].phone_id).active = False
    elif caso == "familiar":
        linea = db.get(WhatsappPhone, esperando.phone_id)
        linea.owner_usuario_id = vendedora.id
        db.add(WhatsappFamiliar(phone_id=linea.id, numero=esperando.peer_phone, duenio_usuario_id=vendedora.id))
    db.commit()
    assert esperando.id in _ve(db, vendedora)["filtro"]


@pytest.mark.parametrize("dos_prestamos", [False, True], ids=["one-loan", "and-the-whole-line"])
@pytest.mark.parametrize("motivo", ["familiar", "line_off"])
def test_a_chat_that_cannot_be_answered_by_the_chosen_line_waits_for_the_seller(
    client, auth_headers, db, responder, active_user, vendedora, esperando, prestar, lineas, waha, motivo, dos_prestamos
):
    """A familiar of the line the answers leave by: the send is refused, so it can't be who covers who has it pending.
    The customer's loan decides (`route`), whatever else that person was lent."""
    antes, pendientes = _ve(db, vendedora), _ve(db, active_user)["mis_pendientes"] or 0
    beto = db.get(WhatsappPhone, lineas["beto"].phone_id)
    prestar(responder_phone_id=beto.id)
    if dos_prestamos:
        prestar(True)
    assert esperando.id not in _ve(db, vendedora)["filtro"]  # so far it is covered

    if motivo == "familiar":
        db.add(WhatsappFamiliar(phone_id=beto.id, numero=esperando.peer_phone))
    else:
        beto.active = False
    db.commit()
    assert _hacer("text", client, auth_headers, db, esperando).status_code == 409
    ella = _ve(db, vendedora)
    assert esperando.id in ella["filtro"]
    assert (ella["mis_pendientes"], ella["bandeja"]) == (antes["mis_pendientes"], antes["bandeja"])
    assert ella["desde"][esperando.id] == antes["desde"][esperando.id]
    if motivo == "familiar":
        assert (_ve(db, active_user)["mis_pendientes"] or 0) == pendientes


def test_only_the_familiar_chat_goes_back_and_not_from_another_person_who_can_answer(
    db, responder, active_user, vendedora, esperando, prestar, lineas, colega
):
    beto = lineas["beto"].phone_id
    otro = WhatsappChat(
        phone_id=esperando.phone_id, chat_key="5491100000777", jid="5491100000777@c.us", peer_phone="5491100000777",
        is_group=False, last_message_at=esperando.last_message_at, last_inbound_at=esperando.last_inbound_at,
    )  # fmt: skip
    db.add_all([otro, WhatsappFamiliar(phone_id=beto, numero=esperando.peer_phone)])
    db.commit()
    prestar(True, responder_phone_id=beto)
    assert {esperando.id, otro.id} & _ve(db, vendedora)["filtro"] == {esperando.id}

    prestar(True, usuario_id=colega.id)  # by the lent line itself: this one can
    assert not {esperando.id, otro.id} & _ve(db, vendedora)["filtro"]


def test_a_familiar_chat_of_the_other_line_waited_for_the_seller_all_along(
    db, responder, vendedora, esperando, prestar, lineas
):
    beto = lineas["beto"].phone_id
    antes = _ve(db, vendedora)["desde"][esperando.id]
    db.add(WhatsappFamiliar(phone_id=beto, numero=esperando.peer_phone))
    prestar(True, responder_phone_id=beto, revocado_at=_ahora() - timedelta(minutes=30))
    assert _ve(db, vendedora)["desde"][esperando.id] == antes


def test_a_loan_that_ends_while_the_chat_opens_is_no_error(client, auth_headers, responder, ana, prestar, monkeypatch):
    """Read live, and over by the time its details are read."""
    prestar()
    monkeypatch.setattr("app.services.whatsapp_accesos.listar", lambda *a, **k: [])
    r = client.get(f"{API}/chats/{ana.id}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["prestamo"] is None and r.json()["puede_responder"] is False


@pytest.mark.parametrize("como", ["expired", "removed"])
def test_when_the_loan_ends_it_waits_for_the_seller_from_that_moment(
    db, responder, vendedora, esperando, prestar, como
):
    fin = _ahora() - timedelta(minutes=30)
    prestar(True, **({"hasta": fin} if como == "expired" else {"revocado_at": fin, "hasta": _ahora()}))
    ella = _ve(db, vendedora)
    assert esperando.id in ella["filtro"]
    desde = ella["desde"][esperando.id]
    assert abs(desde.replace(tzinfo=timezone.utc) - fin) < timedelta(seconds=2)


def test_the_sellers_top_bar_does_not_count_what_is_covered(db, responder, vendedora, esperando, prestar):
    from app.services import whatsapp_bandeja as bandeja
    from app.services.whatsapp_accesos import lector_de

    lector = lector_de(db, vendedora)
    bandeja.unread_chats(db, lector, limit=5)  # her count starts
    db.add(
        WhatsappMessage(
            waha_id="false_NUEVO",
            phone_id=esperando.phone_id,
            chat_id=esperando.id,
            from_me=False,
            ts=_ahora() + timedelta(seconds=5),
            kind="conversation",
            body="¿Hola?",
            has_media=False,
        )
    )
    db.commit()
    assert bandeja.unread_chats(db, lector, limit=5)[1] == 1
    prestar(True)
    assert bandeja.unread_chats(db, lector, limit=5)[1:3] == (0, 0)


def test_answered_by_another_line_the_lent_chat_stops_waiting_until_the_customer_writes_there_again(
    client, auth_headers, responder, db, active_user, esperando, prestar, waha, lineas
):
    prestar(True, responder_phone_id=lineas["general"].phone_id)
    assert esperando.id in _ve(db, active_user)["filtro"]
    r = _hacer("text", client, auth_headers, db, esperando)
    assert r.status_code == 201, r.text
    assert waha["salidas"][0][0] == "Ventas_Prueba"
    assert esperando.id not in _ve(db, active_user)["filtro"]

    db.refresh(esperando)
    respondido = esperando.last_outbound_at.replace(tzinfo=timezone.utc)
    esperando.last_inbound_at = respondido + timedelta(minutes=1)
    db.commit()
    from app.services import whatsapp_bandeja as bandeja
    from app.services.whatsapp_accesos import lector_de

    items, *_ = bandeja.listar_chats(
        db,
        phone_id=None,
        filtro="sin_responder",
        q=None,
        lector=lector_de(db, active_user),
        limit=50,
        offset=0,
        ahora=respondido + timedelta(hours=2),
    )
    assert esperando.id in {c.chat_id for c in items}


def test_lending_and_taking_away_tells_the_seller_and_who_covers(
    client,
    auth_headers,
    responder,
    db,
    active_user,
    rol_admin,
    grant_permiso,
    admin_auth_headers,
    vendedora,
    ana,
    monkeypatch,
):
    from app.services.whatsapp import live

    for permiso in ("whatsapp.ver", "whatsapp.prestar"):
        grant_permiso(rol_admin, permiso)
    avisos = []
    monkeypatch.setattr(live, "publish_access_changed", avisos.append)
    cuerpo = {"usuario_id": active_user.id, "alcance": "linea", "phone_id": ana.phone_id}
    r = client.post(ACCESOS, json=cuerpo, headers=admin_auth_headers)
    assert r.status_code == 201, r.text
    assert sorted(avisos) == sorted([active_user.id, vendedora.id])
    avisos.clear()
    assert client.delete(f"{ACCESOS}/{r.json()['id']}", headers=admin_auth_headers).status_code == 204
    assert sorted(avisos) == sorted([active_user.id, vendedora.id])


@pytest.fixture()
def admin_presta(client, rol_admin, grant_permiso, admin_auth_headers, active_user, ana):
    """An administrator lends to the user through the API."""
    for permiso in ("whatsapp.ver", "whatsapp.prestar"):
        grant_permiso(rol_admin, permiso)

    def _presta(**cambios):
        cuerpo = {"usuario_id": active_user.id, "phone_id": ana.phone_id, **cambios}
        return client.post(ACCESOS, json=cuerpo, headers=admin_auth_headers)

    return _presta


def test_a_customers_loans_include_the_whole_line_he_writes_to(
    client, auth_headers, responder, db, ana, prestar, lineas
):
    linea = prestar(True)

    def de(cust_id):
        r = client.get(ACCESOS, params={"cust_id": cust_id}, headers=auth_headers)
        return [(a["id"], a["cust_id"]) for a in r.json()]

    assert de(100) == [(linea.id, None)]
    assert de(999) == []  # he has no chat on that line
    db.add(WhatsappFamiliar(phone_id=ana.phone_id, numero=ana.peer_phone))
    db.commit()
    assert de(100) == []  # a familiar chat is not lent with the line


@pytest.mark.parametrize("alcance", ["cliente", "linea"])
def test_an_old_read_only_loan_is_replaced_only_when_asked(responder, db, prestar, admin_presta, alcance):
    viejo = prestar(alcance == "linea", puede_responder=False)
    cuerpo = {"alcance": alcance, **({"cust_id": 100} if alcance == "cliente" else {})}
    r = admin_presta(**cuerpo)
    assert r.status_code == 409 and "solo para leer" in r.text
    db.refresh(viejo)
    assert viejo.revocado_at is None

    r = admin_presta(**cuerpo, reemplazar=True)
    assert r.status_code == 201, r.text
    assert r.json()["responde"] is True
    db.refresh(viejo)
    assert viejo.revocado_at is not None and viejo.revocado_por is not None
    acciones = [a.tipo_accion for a in db.query(Auditoria).order_by(Auditoria.id)]
    assert acciones[-2:] == [TipoAccion.WHATSAPP_ACCESO_REVOCADO, TipoAccion.WHATSAPP_ACCESO_OTORGADO]


def test_a_loan_that_answers_is_never_replaced(responder, prestar, admin_presta):
    prestar(True)
    r = admin_presta(alcance="linea", reemplazar=True)
    assert r.status_code == 409 and "quitalo primero" in r.text


# --- Quick replies (#2995) --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cambios,estado",
    [
        ({}, 200),
        ({"linea_entera": True}, 200),
        ({"puede_responder": False}, 403),
        ({"revocado_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}, 404),
    ],
    ids=["customer", "whole-line", "read-only", "taken-away"],
)
def test_the_values_of_the_variables_are_for_whoever_may_answer_the_chat(
    client, auth_headers, responder, ana, prestar, cambios, estado
):
    prestar(**cambios)
    url = f"{API}/chats/{ana.id}/text-values"
    r = client.get(url, headers=auth_headers)
    assert r.status_code == estado, r.text
    r = client.put(url, json={"variable_id": None, "value": "Juli"}, headers=auth_headers)
    assert r.status_code == (204 if estado == 200 else estado), r.text
    if estado == 200:
        assert client.get(url, headers=auth_headers).json()["nombre"] == "Juli"


def test_the_values_can_be_read_when_the_loan_answers_by_another_line(
    client, auth_headers, responder, lineas, ana, prestar
):
    prestar(responder_phone_id=lineas["beto"].phone_id)
    assert client.get(f"{API}/chats/{ana.id}/text-values", headers=auth_headers).status_code == 200
