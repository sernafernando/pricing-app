"""W1 (handoffs/whatsapp-vendedores-plan.md, Design §1; B6 of waha-bandeja-plan.md): `POST /api/whatsapp/chats/{id}/
mensajes` sends a text from the line that received the chat (`chat.phone_id` -> its WAHA session, to `chat.jid`).
Only `whatsapp.responder` on the shared line or the user's own line; never through a grant or `ver_todas_lineas`,
never the `test` session nor an inactive phone. Idempotent by `client_id`, audited, and the sent message is stored
from WAHA's answer. WAHA is a fake behind httpx.MockTransport. Invented numbers and names."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.whatsapp import WhatsappAccesoCliente, WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone

URL = "/api/whatsapp/chats/{}/mensajes"
BETO, ANA = 31, 30
AHORA = datetime.now(timezone.utc)


@pytest.fixture()
def waha(monkeypatch):
    """A fake WAHA. `pedidos`: every sendText; `estados`: every session status read. `falla` / `timeout`: how
    sendText fails; `sesion`: the session status answered (WORKING); `sesion_falla`: HTTP status or "timeout" for
    the status read itself."""
    import httpx

    from app.core.config import settings
    from app.services.whatsapp import envios

    estado = {
        "pedidos": [],
        "estados": [],
        "falla": None,
        "timeout": False,
        "sesion": "WORKING",
        "sesion_falla": None,
        "me": {"id": "5491100000860@c.us"},
    }

    def responder(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            estado["estados"].append(request.url.path)
            if estado["sesion_falla"] == "timeout":
                raise httpx.ReadTimeout("WAHA is slow", request=request)
            if estado["sesion_falla"]:
                return httpx.Response(estado["sesion_falla"], json={"error": "boom"})
            nombre = request.url.path.split("/")[-1]
            return httpx.Response(200, json={"name": nombre, "status": estado["sesion"], "me": estado["me"]})
        cuerpo = json.loads(request.content)
        estado["pedidos"].append((request.method, request.url.path, cuerpo))
        if estado["timeout"]:
            raise httpx.ReadTimeout("WAHA is slow", request=request)
        if estado["falla"]:
            return httpx.Response(estado["falla"], json={"error": "boom"})
        n = len(estado["pedidos"])
        return httpx.Response(
            201,
            json={
                "id": f"true_{cuerpo['chatId']}_ENVIO{n}",
                "timestamp": int(AHORA.timestamp()),
                "fromMe": True,
                "body": cuerpo["text"],
                "ack": 1,
            },
        )

    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(envios, "_transporte", lambda: httpx.MockTransport(responder))
    return estado


@pytest.fixture()
def lineas(db):
    """Chats on: the shared line, Beto's own line, Ana's own line, the WAHA `test` session and an inactive phone."""
    phones = {
        "general": WhatsappPhone(session="Ventas_Prueba", label="General", active=True, numero="5491100000860"),
        "beto": WhatsappPhone(session="Beto_Prueba", label="Beto", sm_id=BETO, active=True, numero="5491100000860"),
        "ana": WhatsappPhone(session="Ana_Prueba", label="Ana", sm_id=ANA, active=True, numero="5491100000860"),
        "test": WhatsappPhone(session="test", label="Prueba WAHA", active=True, numero="5491100000860"),
        "TEST": WhatsappPhone(session="TEST", label="Prueba WAHA 2", active=True, numero="5491100000860"),
        "apagado": WhatsappPhone(session="Viejo_Prueba", label="Viejo", active=False, numero="5491100000860"),
    }
    db.add_all(phones.values())
    db.flush()
    chats = {}
    for i, (clave, phone) in enumerate(phones.items()):
        peer = f"549110000000{i}"
        chats[clave] = WhatsappChat(
            phone_id=phone.id, chat_key=peer, jid=f"{peer}@c.us", peer_phone=peer, is_group=False, cust_id=None
        )
        db.add(chats[clave])
    db.flush()
    return chats


@pytest.fixture()
def responder(rol_ventas, grant_permiso, active_user, db):
    grant_permiso(rol_ventas, "whatsapp.ver")
    grant_permiso(rol_ventas, "whatsapp.responder")
    active_user.sm_id = BETO
    db.commit()


def _enviar(client, headers, chat, client_id="c-0001-abcd", texto="Hola, te paso el precio"):
    return client.post(URL.format(chat.id), headers=headers, json={"texto": texto, "client_id": client_id})


def test_sends_from_the_chats_own_line_to_the_chat(client, auth_headers, lineas, responder, waha):
    r = _enviar(client, auth_headers, lineas["general"])
    assert r.status_code == 201, r.text
    assert waha["pedidos"] == [
        (
            "POST",
            "/api/sendText",
            {"session": "Ventas_Prueba", "chatId": lineas["general"].jid, "text": "Hola, te paso el precio"},
        )
    ]
    assert _enviar(client, auth_headers, lineas["beto"], client_id="c-0002-abcd").status_code == 201
    assert waha["pedidos"][1][2]["session"] == "Beto_Prueba"


def test_answers_the_stored_message_as_the_chat_shows_it(client, auth_headers, lineas, responder, waha, db):
    r = _enviar(client, auth_headers, lineas["general"])
    chat = lineas["general"]
    m = db.query(WhatsappMessage).one()
    assert (m.waha_id, m.chat_id, m.phone_id, m.from_me, m.body) == (
        f"true_{chat.jid}_ENVIO1",
        chat.id,
        chat.phone_id,
        True,
        "Hola, te paso el precio",
    )
    body = r.json()
    assert (body["id"], body["de_mi"], body["texto"], body["ack"], body["cita"]) == (
        m.id,
        True,
        "Hola, te paso el precio",
        1,
        None,
    )
    listado = client.get(URL.format(chat.id), headers=auth_headers).json()["items"]
    assert listado == [body]
    db.refresh(chat)
    assert chat.last_outbound_at is not None


def test_same_client_id_twice_sends_once_and_answers_the_same(client, auth_headers, lineas, responder, waha, db):
    primero = _enviar(client, auth_headers, lineas["general"])
    segundo = _enviar(client, auth_headers, lineas["general"])
    assert (primero.status_code, segundo.status_code) == (201, 200)
    assert segundo.json() == primero.json()
    assert len(waha["pedidos"]) == 1
    assert db.query(WhatsappEnvio).count() == 1
    assert db.query(WhatsappMessage).count() == 1


def test_a_client_id_reused_for_another_chat_user_or_text_never_replays_nor_sends(
    client, auth_headers, lineas, responder, waha, db, rol_ventas
):
    from app.core.security import get_password_hash
    from app.models.usuario import AuthProvider, RolUsuario, Usuario

    otro = Usuario(
        username="otro",
        email="otro@example.com",
        nombre="Otro",
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(otro)
    db.flush()
    db.add(
        WhatsappEnvio(
            client_id="c-ajeno-0001",
            chat_id=lineas["general"].id,
            usuario_id=otro.id,
            texto="Hola, te paso el precio",
            estado="enviado",
        )
    )
    db.commit()
    assert _enviar(client, auth_headers, lineas["general"], client_id="c-ajeno-0001").status_code == 409
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201
    assert _enviar(client, auth_headers, lineas["beto"]).status_code == 409
    assert _enviar(client, auth_headers, lineas["general"], texto="Otro texto").status_code == 409
    assert len(waha["pedidos"]) == 1


def test_needs_whatsapp_responder(client, auth_headers, lineas, rol_ventas, grant_permiso, waha):
    grant_permiso(rol_ventas, "whatsapp.ver")
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 403
    assert waha["pedidos"] == []


def test_never_on_another_sellers_line_even_with_a_grant_or_every_line(
    client, auth_headers, lineas, responder, rol_ventas, grant_permiso, active_user, waha, db
):
    ana = lineas["ana"]
    assert _enviar(client, auth_headers, ana).status_code == 404  # not even read: not his line
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")
    ana.cust_id, ana.link_status = 100, "vinculado"
    db.add(
        WhatsappAccesoCliente(
            usuario_id=active_user.id, cust_id=100, phone_id=ana.phone_id, desde=AHORA - timedelta(days=1)
        )
    )
    db.commit()
    r = _enviar(client, auth_headers, ana)
    assert r.status_code == 403, r.text
    assert waha["pedidos"] == []
    assert db.query(WhatsappEnvio).count() == 0


@pytest.mark.parametrize("linea", ["test", "TEST", "apagado"])
def test_never_the_test_session_nor_an_inactive_phone(client, auth_headers, lineas, responder, waha, linea):
    r = _enviar(client, auth_headers, lineas[linea])
    assert r.status_code == 409, r.text
    assert r.json()["detail"]
    assert waha["pedidos"] == []


@pytest.mark.parametrize("cambio", [{"is_group": True, "jid": "120363@g.us"}, {"peer_phone": None}])
def test_never_to_a_group_nor_a_chat_without_a_number(client, auth_headers, lineas, responder, waha, db, cambio):
    chat = lineas["general"]
    for campo, valor in cambio.items():
        setattr(chat, campo, valor)
    db.commit()
    assert _enviar(client, auth_headers, chat).status_code == 404
    assert waha["pedidos"] == []


def test_a_refused_send_stores_nothing_and_the_same_client_id_can_retry(
    client, auth_headers, lineas, responder, waha, db
):
    waha["falla"] = 400  # refused by WAHA: it surely never left
    r = _enviar(client, auth_headers, lineas["general"])
    assert r.status_code == 502, r.text
    assert r.json()["detail"] and "codigo" not in r.json()  # surely not sent: no `envio_incierto`
    assert db.query(WhatsappMessage).count() == 0
    assert db.query(WhatsappEnvio).one().estado == "error"
    waha["falla"] = None
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201
    assert len(waha["pedidos"]) == 2
    assert db.query(WhatsappMessage).count() == 1
    db.expire_all()
    assert db.query(WhatsappEnvio).one().estado == "enviado"


def test_a_timeout_answers_504_and_the_replay_is_409_without_sending(client, auth_headers, lineas, responder, waha, db):
    waha["timeout"] = True
    r = _enviar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()["codigo"]) == (504, "envio_incierto")  # "maybe sent", not "not sent"
    assert db.query(WhatsappEnvio).one().estado == "incierto"
    waha["timeout"] = False
    r = _enviar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()["codigo"]) == (409, "envio_incierto")
    assert "puede haberse enviado" in r.json()["detail"]
    assert len(waha["pedidos"]) == 1
    assert db.query(WhatsappMessage).count() == 0


@pytest.mark.parametrize("falla", [500, 504])
def test_a_waha_server_error_may_have_left_so_it_is_never_resent(
    client, auth_headers, lineas, responder, waha, db, falla
):
    waha["falla"] = falla
    r = _enviar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()["codigo"]) == (502, "envio_incierto")
    assert db.query(WhatsappEnvio).one().estado == "incierto"
    waha["falla"] = None
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 409
    assert len(waha["pedidos"]) == 1


def test_every_send_is_audited(client, auth_headers, lineas, responder, waha, db, active_user):
    _enviar(client, auth_headers, lineas["general"])
    fila = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_ENVIADO).one()
    assert (fila.usuario_id, fila.entidad_tipo, fila.entidad_id) == (
        active_user.id,
        "whatsapp_chat",
        lineas["general"].id,
    )
    assert fila.valores_nuevos["envio_id"] == db.query(WhatsappEnvio).one().id


@pytest.mark.parametrize("texto", ["", "   ", "x" * 4097])
def test_empty_or_oversized_text_is_refused(client, auth_headers, lineas, responder, waha, texto):
    assert _enviar(client, auth_headers, lineas["general"], texto=texto).status_code == 422
    assert waha["pedidos"] == []


def test_unconfigured_waha_records_nothing(client, auth_headers, lineas, responder, waha, db, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WAHA_URL", None)
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 503
    assert db.query(WhatsappEnvio).count() == 0
    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201


def test_a_failure_storing_the_copy_still_ends_the_send_as_sent(
    client, auth_headers, lineas, responder, waha, db, monkeypatch
):
    from app.services.whatsapp import envios

    def roto(*args, **kwargs):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(envios, "_guardar_mensaje", roto)
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 202
    assert db.query(WhatsappEnvio).one().estado == "enviado"
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 202
    assert len(waha["pedidos"]) == 1


@pytest.mark.parametrize(
    "hace,estado_final", [(timedelta(seconds=10), "pendiente"), (timedelta(minutes=5), "incierto")]
)
def test_a_pending_send_is_not_sent_again_and_a_stale_one_turns_uncertain(
    client, auth_headers, lineas, responder, waha, db, active_user, hace, estado_final
):
    db.add(
        WhatsappEnvio(
            client_id="c-0001-abcd",
            chat_id=lineas["general"].id,
            usuario_id=active_user.id,
            texto="Hola, te paso el precio",
            estado="pendiente",
            updated_at=datetime.now(timezone.utc) - hace,
        )
    )
    db.commit()
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 409
    assert waha["pedidos"] == []
    db.expire_all()
    assert db.query(WhatsappEnvio).one().estado == estado_final


def test_chat_detail_says_whether_the_user_may_reply_with_the_sends_own_check(
    client, auth_headers, lineas, responder, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")

    def puede(chat):
        r = client.get(f"/api/whatsapp/chats/{chat.id}", headers=auth_headers)
        assert r.status_code == 200, r.text
        return r.json()["puede_responder"]

    assert (puede(lineas["general"]), puede(lineas["beto"]), puede(lineas["ana"])) == (True, True, False)


def test_chat_detail_without_whatsapp_responder_may_not_reply(client, auth_headers, lineas, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver")
    r = client.get(f"/api/whatsapp/chats/{lineas['general'].id}", headers=auth_headers)
    assert r.json()["puede_responder"] is False


# --- cita_id: reply quoting a stored message of the same chat (WAHA `reply_to`) ---


def _citable(db, chat, waha_id="false_5491100000000@c.us_CITA1", body="¿Tienen stock?"):
    m = WhatsappMessage(
        waha_id=waha_id, phone_id=chat.phone_id, chat_id=chat.id, ts=AHORA, from_me=False, body=body, has_media=False
    )
    db.add(m)
    db.commit()
    return m


def _citar(client, headers, chat, cita_id, client_id="c-0001-abcd"):
    return client.post(
        URL.format(chat.id), headers=headers, json={"texto": "Sí, hay", "client_id": client_id, "cita_id": cita_id}
    )


def test_a_quote_is_sent_as_reply_to_and_comes_back_in_the_message(client, auth_headers, lineas, responder, waha, db):
    citado = _citable(db, lineas["general"])
    r = _citar(client, auth_headers, lineas["general"], citado.id)
    assert r.status_code == 201, r.text
    assert waha["pedidos"][0][2]["reply_to"] == citado.waha_id
    assert r.json()["cita"] == {"de_mi": False, "texto": "¿Tienen stock?", "media_tipo": None}
    enviado = db.query(WhatsappMessage).filter(WhatsappMessage.id == r.json()["id"]).one()
    assert enviado.reply_to_waha_id == citado.waha_id


def test_without_a_quote_no_reply_to_is_sent(client, auth_headers, lineas, responder, waha):
    _enviar(client, auth_headers, lineas["general"])
    assert "reply_to" not in waha["pedidos"][0][2]


@pytest.mark.parametrize("cual", ["otro_chat", "inexistente"])
def test_a_quote_must_be_a_message_of_the_same_chat(client, auth_headers, lineas, responder, waha, db, cual):
    ajeno = _citable(db, lineas["beto"])
    cita_id = ajeno.id if cual == "otro_chat" else 999999
    r = _citar(client, auth_headers, lineas["general"], cita_id)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]
    assert waha["pedidos"] == []


def test_a_replay_must_carry_the_same_quote(client, auth_headers, lineas, responder, waha, db):
    citado = _citable(db, lineas["general"])
    otro = _citable(db, lineas["general"], waha_id="false_5491100000000@c.us_CITA2", body="¿Y el precio?")
    assert _citar(client, auth_headers, lineas["general"], citado.id).status_code == 201
    assert _citar(client, auth_headers, lineas["general"], citado.id).status_code == 200
    assert _citar(client, auth_headers, lineas["general"], otro.id).status_code == 409
    assert _citar(client, auth_headers, lineas["general"], None).status_code == 409
    assert len(waha["pedidos"]) == 1


# --- the line's WAHA session must be WORKING before sendText ---

DESCONECTADA = "La línea está desconectada; el mensaje no se envió."


def test_the_session_status_is_read_before_sending(client, auth_headers, lineas, responder, waha):
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201
    assert waha["estados"] == ["/api/sessions/Ventas_Prueba"]
    assert len(waha["pedidos"]) == 1


@pytest.mark.parametrize("sesion", ["STOPPED", "FAILED", "SCAN_QR_CODE", "STARTING"])
def test_a_disconnected_line_sends_nothing_and_the_same_client_id_retries_later(
    client, auth_headers, lineas, responder, waha, db, sesion
):
    waha["sesion"] = sesion
    r = _enviar(client, auth_headers, lineas["general"])
    assert (r.status_code, r.json()) == (409, {"detail": DESCONECTADA})
    assert waha["pedidos"] == []
    assert db.query(WhatsappMessage).count() == 0
    assert db.query(WhatsappEnvio).one().estado == "error"
    waha["sesion"] = "WORKING"
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201
    assert len(waha["pedidos"]) == 1


@pytest.mark.parametrize("falla,codigo", [(500, 502), ("timeout", 504)])
def test_a_failed_status_read_never_sends_and_stays_retryable(
    client, auth_headers, lineas, responder, waha, db, falla, codigo
):
    waha["sesion_falla"] = falla
    r = _enviar(client, auth_headers, lineas["general"])
    assert r.status_code == codigo, r.text
    assert r.json()["detail"]
    assert waha["pedidos"] == []
    assert db.query(WhatsappEnvio).one().estado == "error"
    waha["sesion_falla"] = None
    assert _enviar(client, auth_headers, lineas["general"]).status_code == 201


def test_chat_detail_never_asks_waha(client, auth_headers, lineas, responder, waha):
    assert client.get(f"/api/whatsapp/chats/{lineas['general'].id}", headers=auth_headers).status_code == 200
    assert waha["estados"] == [] and waha["pedidos"] == []


# --- general line, the customer's seller (owner L3: "que cuando quiera mandar el mensaje le avise que el cliente no
# es de él, y si quiere escribir igual") ---

GENERICO = 10  # a generic GBP vendedor: the seller assigned in Pricing decides


@pytest.fixture()
def cliente_de(db, lineas):
    """Link the general line's chat to customer 100 whose seller (assigned in Pricing) is `sm_id`; `usuario` =
    None (no Pricing user for that seller), "activo" or "inactivo"."""
    from app.core.security import get_password_hash
    from app.models.cliente_contacto import ClienteVendedor
    from app.models.tb_customer import TBCustomer
    from app.models.tb_salesman import TBSalesman
    from app.models.usuario import AuthProvider, RolUsuario, Usuario

    def crear(sm_id, usuario="activo"):
        db.add_all(
            [
                TBSalesman(comp_id=1, sm_id=ANA, sm_name="ANA VENTAS"),
                TBSalesman(comp_id=1, sm_id=BETO, sm_name="BETO VENTAS"),
                TBCustomer(comp_id=1, cust_id=100, cust_name="FERRETERIA EL TALLER SRL", sm_id=GENERICO),
            ]
        )
        if sm_id is not None:
            db.add(ClienteVendedor(cust_id=100, sm_id=sm_id))
        if usuario is not None and sm_id == ANA:
            db.add(
                Usuario(
                    username="ana",
                    email="ana@example.com",
                    nombre="Ana",
                    password_hash=get_password_hash("x"),
                    rol=RolUsuario.VENTAS,
                    auth_provider=AuthProvider.LOCAL,
                    activo=usuario == "activo",
                    sm_id=ANA,
                )
            )
        chat = lineas["general"]
        chat.cust_id, chat.link_status = 100, "vinculado"
        db.commit()
        return chat

    return crear


def _ajeno(client, headers, chat, confirmar=None, client_id="c-0001-abcd"):
    cuerpo = {"texto": "Hola", "client_id": client_id}
    if confirmar is not None:
        cuerpo["confirmar_cliente_ajeno"] = confirmar
    return client.post(URL.format(chat.id), headers=headers, json=cuerpo)


def _detalle(client, headers, chat):
    r = client.get(f"/api/whatsapp/chats/{chat.id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_another_sellers_customer_asks_first_and_records_nothing(client, auth_headers, cliente_de, responder, waha, db):
    chat = cliente_de(ANA)
    r = _ajeno(client, auth_headers, chat)
    assert (r.status_code, r.json()) == (
        409,
        {"codigo": "cliente_de_otro_vendedor", "vendedor": "ANA VENTAS", "detail": "Este cliente es de ANA VENTAS."},
    )
    assert (waha["pedidos"], waha["estados"]) == ([], [])
    assert db.query(WhatsappEnvio).count() == 0
    assert _detalle(client, auth_headers, chat)["cliente_de_otro_vendedor"] == "ANA VENTAS"


def test_confirming_sends_with_the_same_client_id_and_records_who_confirmed(
    client, auth_headers, cliente_de, responder, waha, db, active_user
):
    chat = cliente_de(ANA)
    assert _ajeno(client, auth_headers, chat).status_code == 409
    r = _ajeno(client, auth_headers, chat, confirmar=True)
    assert r.status_code == 201, r.text
    assert len(waha["pedidos"]) == 1
    assert db.query(WhatsappEnvio).one().cliente_ajeno_confirmado_por == active_user.id
    fila = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_ENVIADO).one()
    assert (fila.valores_nuevos["cliente_ajeno"], fila.valores_nuevos["vendedor"]) == (True, "ANA VENTAS")
    # A replay without the flag only replays: nothing is sent twice.
    assert _ajeno(client, auth_headers, chat).status_code == 200
    assert len(waha["pedidos"]) == 1


def test_every_line_reader_is_warned_too(client, auth_headers, cliente_de, responder, waha, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")
    r = _ajeno(client, auth_headers, cliente_de(ANA))
    assert r.status_code == 409 and r.json()["codigo"] == "cliente_de_otro_vendedor"
    assert waha["pedidos"] == []


def test_the_users_own_customer_sends_without_asking(client, auth_headers, cliente_de, responder, waha, db):
    chat = cliente_de(BETO)  # the user is BETO
    assert _ajeno(client, auth_headers, chat).status_code == 201
    assert db.query(WhatsappEnvio).one().cliente_ajeno_confirmado_por is None
    assert _detalle(client, auth_headers, chat)["cliente_de_otro_vendedor"] is None


@pytest.mark.parametrize("vendedor,usuario", [(None, None), (ANA, None), (ANA, "inactivo")])
def test_no_seller_or_no_active_user_for_the_seller_is_nobodys_customer(
    client, auth_headers, cliente_de, responder, waha, vendedor, usuario
):
    chat = cliente_de(vendedor, usuario=usuario)
    assert _ajeno(client, auth_headers, chat).status_code == 201
    assert _detalle(client, auth_headers, chat)["cliente_de_otro_vendedor"] is None


def test_an_unlinked_chat_is_nobodys_customer(client, auth_headers, lineas, responder, waha):
    assert _detalle(client, auth_headers, lineas["general"])["cliente_de_otro_vendedor"] is None
    assert _ajeno(client, auth_headers, lineas["general"]).status_code == 201


# --- who sent it (owner L4: "si salieron de nuestro sistema el nombre de quién lo mandó") ---


def test_messages_sent_from_pricing_carry_who_sent_them_and_nothing_else_does(
    client, auth_headers, lineas, responder, waha, db, active_user, query_counter
):
    chat = lineas["general"]
    primero = _enviar(client, auth_headers, chat, client_id="c-0001-abcd")
    assert primero.json()["enviado_por"] == {"usuario_id": active_user.id, "nombre": "Test User"}
    assert _enviar(client, auth_headers, chat, client_id="c-0001-abcd").json()["enviado_por"]["usuario_id"] == (
        active_user.id
    )
    _enviar(client, auth_headers, chat, client_id="c-0002-abcd", texto="Otro")
    db.add_all(
        [
            WhatsappMessage(  # sent from the phone itself: no envío
                waha_id="true_x_TELEFONO",
                phone_id=chat.phone_id,
                chat_id=chat.id,
                ts=AHORA,
                from_me=True,
                body="Del celu",
            ),
            WhatsappMessage(  # the customer's
                waha_id="false_x_ENTRANTE",
                phone_id=chat.phone_id,
                chat_id=chat.id,
                ts=AHORA,
                from_me=False,
                body="Hola",
            ),
        ]
    )
    db.commit()
    with query_counter() as counter:
        items = client.get(URL.format(chat.id), headers=auth_headers).json()["items"]
    por = {m["texto"]: m["enviado_por"] for m in items}
    yo = {"usuario_id": active_user.id, "nombre": "Test User"}
    assert por == {"Hola, te paso el precio": yo, "Otro": yo, "Del celu": None, "Hola": None}
    # For the whole page: who sent them, and which left by another line (a lent chat).
    assert counter.matching("whatsapp_envios") == 2


def test_a_message_the_reconcile_stored_later_is_matched_by_its_whatsapp_id(
    client, auth_headers, lineas, responder, waha, db, active_user, monkeypatch
):
    from app.services.whatsapp import envios

    chat = lineas["general"]
    with monkeypatch.context() as m:
        m.setattr(envios, "_guardar_mensaje", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db hiccup")))
        assert _enviar(client, auth_headers, chat).status_code == 202
    envio = db.query(WhatsappEnvio).one()
    assert envio.mensaje_id is None
    db.add(  # what the reconcile stores 5 minutes later
        WhatsappMessage(
            waha_id=envio.waha_id, phone_id=chat.phone_id, chat_id=chat.id, ts=AHORA, from_me=True, body=envio.texto
        )
    )
    db.commit()
    items = client.get(URL.format(chat.id), headers=auth_headers).json()["items"]
    assert [m["enviado_por"] for m in items] == [{"usuario_id": active_user.id, "nombre": "Test User"}]


def test_who_confirmed_survives_a_failure_storing_the_copy(
    client, auth_headers, cliente_de, responder, waha, db, active_user, monkeypatch
):
    from app.services.whatsapp import envios

    chat = cliente_de(ANA)
    monkeypatch.setattr(envios, "_guardar_mensaje", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db hiccup")))
    assert _ajeno(client, auth_headers, chat, confirmar=True).status_code == 202
    db.expire_all()
    envio = db.query(WhatsappEnvio).one()
    assert (envio.estado, envio.cliente_ajeno_confirmado_por) == ("enviado", active_user.id)


def test_a_message_sent_from_pricing_is_told_to_the_other_open_inboxes_once_stored(
    client, auth_headers, lineas, responder, waha, db, monkeypatch
):
    from app.services.whatsapp import envios

    publicados = []
    monkeypatch.setattr(envios, "publish_changes", lambda _db, c: publicados.append(c.by_chat))
    r = _enviar(client, auth_headers, lineas["general"])
    assert publicados == [{lineas["general"].id: {r.json()["id"]: True}}]
    _enviar(client, auth_headers, lineas["general"])  # a replay sent nothing
    assert len(publicados) == 1


def test_nothing_goes_out_from_another_phone(client, auth_headers, lineas, responder, waha, db):
    """The line's session is connected, but with another number (scanned by mistake): the customer never gets it."""
    chat = lineas["general"]
    phone = db.get(WhatsappPhone, chat.phone_id)
    phone.numero = "5491100000860"
    db.commit()
    waha["me"] = {"id": "5491100000907@c.us"}
    datos = {"texto": "Hola", "client_id": "otro-numero-1"}
    r = client.post(URL.format(chat.id), json=datos, headers=auth_headers)
    assert r.status_code == 409 and waha["pedidos"] == [], r.text
    waha["me"] = {"id": "5491100000860@c.us"}
    r = client.post(URL.format(chat.id), json=datos, headers=auth_headers)
    assert r.status_code == 201 and len(waha["pedidos"]) == 1, r.text


@pytest.mark.parametrize(
    "numero,me,detalle",
    [(None, "5491100000907", "falta el número de esta línea"), ("5491100000860", None, "todavía no confirmó")],
)
def test_nothing_is_sent_from_a_phone_not_known_to_be_the_lines(
    client, auth_headers, lineas, responder, waha, db, numero, me, detalle
):
    db.query(WhatsappPhone).filter_by(session="Ventas_Prueba").update({"numero": numero})
    db.commit()
    waha["me"] = {"id": f"{me}@c.us"} if me else None
    r = _enviar(client, auth_headers, lineas["general"])
    assert r.status_code == 409 and detalle in r.json()["detail"], r.text
    assert waha["pedidos"] == []
