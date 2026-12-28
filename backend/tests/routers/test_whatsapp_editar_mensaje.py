# ruff: noqa: F811 - the imported fixtures are the tests' arguments
"""`PUT /api/whatsapp/mensajes/{id}` (owner 28/12: "se puede agregar el botón de editar un mensaje enviado?"): change a
text we sent, up to 15 minutes later, from the line it went out on. The checks of a send; the text it had stays in
the message's `edit_history` and in the audit. WAHA is a fake behind httpx.MockTransport. Invented numbers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.whatsapp import WhatsappEnvio, WhatsappMessage
from tests.routers.test_whatsapp_envios import lineas, responder  # noqa: F401 - fixtures

URL = "/api/whatsapp/mensajes/{}"
VIEJO, NUEVO = "Quedan 8. Podés pasar hasta las 17.", "Quedan 8. Podés pasar hasta las 18."


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture()
def waha(monkeypatch):
    """A fake WAHA. `pedidos`: every edit; `falla` (HTTP status) / `excepcion`: how it fails; `sesion` and `me`: the
    line's status and phone; `al_editar`: what happens elsewhere while WAHA works."""
    from app.core.config import settings
    from app.services.whatsapp import envios

    estado = {
        "pedidos": [],
        "falla": None,
        "excepcion": None,
        "sesion": "WORKING",
        "sesion_falla": None,
        "me": {"id": "5491100000860@c.us"},
        "al_editar": None,
    }

    def contestar(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            if estado["sesion_falla"] == "timeout":
                raise httpx.ReadTimeout("no answer", request=request)
            if estado["sesion_falla"]:
                return httpx.Response(estado["sesion_falla"], json={"error": "boom"})
            return httpx.Response(200, json={"status": estado["sesion"], "me": estado["me"]})
        estado["pedidos"].append((request.method, request.url.raw_path.decode(), json.loads(request.content)))
        if estado["al_editar"]:
            estado["al_editar"]()
        if estado["excepcion"]:
            raise estado["excepcion"]("no answer", request=request)
        if estado["falla"]:
            return httpx.Response(estado["falla"], json={"error": "boom"})
        return httpx.Response(200, json={"id": "true_x_OTRO", "timestamp": int(_ahora().timestamp())})

    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(envios, "_transporte", lambda: httpx.MockTransport(contestar))
    return estado


@pytest.fixture()
def publicado(monkeypatch):
    from app.services.whatsapp import edicion

    cambios = []
    monkeypatch.setattr(edicion, "publish_changes", lambda _db, c: cambios.append(c.by_chat))
    return cambios


def _mensaje(db, chat, *, hace=timedelta(minutes=2), **extra) -> WhatsappMessage:
    campos = {"from_me": True, "kind": "conversation", "body": VIEJO, "has_media": False, "ack": 3} | extra
    m = WhatsappMessage(
        waha_id=f"true_{chat.jid}_M{chat.id}", phone_id=chat.phone_id, chat_id=chat.id, ts=_ahora() - hace, **campos
    )
    db.add(m)
    db.commit()
    return m


def _editar(client, headers, m, texto=NUEVO, **extra):
    return client.put(URL.format(m.id), headers=headers, json={"texto": texto, **extra})


def _intacto(db, m) -> bool:
    db.refresh(m)
    return (m.body, m.edited_at, m.edit_history) == (VIEJO, None, None) and db.query(Auditoria).count() == 0


def test_edits_it_on_its_own_line_and_keeps_the_text_it_had(
    client,
    auth_headers,
    lineas,
    responder,
    waha,
    publicado,
    db,
    active_user,
):
    chat = lineas["general"]
    m = _mensaje(db, chat)
    r = _editar(client, auth_headers, m)
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["texto"], r.json()["editado"]) == (m.id, NUEVO, True)
    jid = chat.jid.replace("@", "%40")
    assert waha["pedidos"] == [
        ("PUT", f"/api/Ventas_Prueba/chats/{jid}/messages/true_{jid}_M{chat.id}", {"text": NUEVO})
    ]
    db.refresh(m)
    assert m.body == NUEVO and m.edited_at is not None and r.json()["editado_at"]
    assert [h["texto"] for h in m.edit_history] == [VIEJO]
    fila = db.query(Auditoria).one()
    assert (fila.tipo_accion, fila.usuario_id, fila.entidad_tipo, fila.entidad_id) == (
        TipoAccion.WHATSAPP_MENSAJE_EDITADO,
        active_user.id,
        "whatsapp_chat",
        chat.id,
    )
    assert fila.valores_anteriores == {"texto": VIEJO}
    assert fila.valores_nuevos["mensaje_id"] == m.id and fila.valores_nuevos["texto"] == NUEVO
    assert publicado == [{chat.id: {m.id: True}}]  # True: the chat list shows its last message, so it is asked again


def test_a_second_edit_adds_to_the_history(client, auth_headers, lineas, responder, waha, db):
    m = _mensaje(db, lineas["general"])
    _editar(client, auth_headers, m)
    assert _editar(client, auth_headers, m, "Quedan 7.").status_code == 200
    db.refresh(m)
    assert [h["texto"] for h in m.edit_history] == [VIEJO, NUEVO]
    assert m.body == "Quedan 7."


def test_the_same_text_changes_nothing(client, auth_headers, lineas, responder, waha, db):
    m = _mensaje(db, lineas["general"])
    r = _editar(client, auth_headers, m, VIEJO)
    assert (r.status_code, r.json()["editado"]) == (200, False)
    assert waha["pedidos"] == [] and _intacto(db, m)


def test_the_webhook_telling_the_same_edit_first_leaves_one_history_row_and_the_audit(
    client,
    auth_headers,
    lineas,
    responder,
    waha,
    db,
):
    """WAHA may tell our own edit to the webhook before it answers us."""
    m = _mensaje(db, lineas["general"])

    def webhook():
        db.query(WhatsappMessage).filter_by(id=m.id).update(
            {"body": NUEVO, "edited_at": _ahora(), "edit_history": [{"texto": VIEJO, "hasta": "x"}]}
        )
        db.commit()

    waha["al_editar"] = webhook
    assert _editar(client, auth_headers, m).status_code == 200
    db.refresh(m)
    assert [h["texto"] for h in m.edit_history] == [VIEJO]
    assert db.query(Auditoria).one().valores_anteriores == {"texto": VIEJO}


@pytest.mark.parametrize(
    "extra",
    [
        {"from_me": False},
        {"has_media": True, "media_mimetype": "image/png", "kind": "imageMessage"},
        {"kind": "contactMessage"},
        {"revoked_at": datetime(2026, 12, 28, tzinfo=timezone.utc)},
    ],
)
def test_only_a_text_of_ours_can_be_edited(client, auth_headers, lineas, responder, waha, db, extra):
    m = _mensaje(db, lineas["general"], **extra)
    assert _editar(client, auth_headers, m).status_code == 422
    assert waha["pedidos"] == [] and _intacto(db, m)


def test_after_15_minutes_it_is_refused(client, auth_headers, lineas, responder, waha, db):
    m = _mensaje(db, lineas["general"], hace=timedelta(minutes=15, seconds=5))
    r = _editar(client, auth_headers, m)
    assert r.status_code == 409 and "15 minutos" in r.json()["detail"]
    assert waha["pedidos"] == [] and _intacto(db, m)


def test_the_chat_says_until_when_each_message_can_be_edited(client, auth_headers, lineas, responder, db):
    chat = lineas["general"]
    m = _mensaje(db, chat)
    db.add(
        WhatsappMessage(
            waha_id="false_x",
            phone_id=chat.phone_id,
            chat_id=chat.id,
            from_me=False,
            ts=m.ts,
            kind="conversation",
            body="a",
        )
    )
    db.commit()
    items = client.get(f"/api/whatsapp/chats/{chat.id}/mensajes", headers=auth_headers).json()["items"]
    hasta = {i["id"]: i["editable_hasta"] for i in items}
    limite = datetime.fromisoformat(hasta.pop(m.id).replace("Z", "+00:00")).replace(tzinfo=None)
    assert limite == m.ts.replace(tzinfo=None) + timedelta(minutes=15)
    assert list(hasta.values()) == [None]


def test_who_may_not_answer_may_not_edit(client, auth_headers, lineas, responder, waha, db):
    ajeno, apagado = _mensaje(db, lineas["ana"]), _mensaje(db, lineas["apagado"])
    assert _editar(client, auth_headers, ajeno).status_code in (403, 404)
    assert _editar(client, auth_headers, apagado).status_code in (404, 409)
    assert client.put(URL.format(999999), headers=auth_headers, json={"texto": "x"}).status_code == 404
    assert waha["pedidos"] == []


def test_reading_whatsapp_is_not_enough(client, auth_headers, lineas, rol_ventas, grant_permiso, waha, db):
    grant_permiso(rol_ventas, "whatsapp.ver")
    m = _mensaje(db, lineas["general"])
    assert _editar(client, auth_headers, m).status_code == 403
    assert waha["pedidos"] == [] and _intacto(db, m)


@pytest.mark.parametrize(
    "cambio,dice",
    [
        ({"sesion": "STOPPED"}, "desconectada"),
        ({"me": {"id": "5491100000907@c.us"}}, "otro número"),
        ({"me": None}, "qué celular"),
    ],
)
def test_a_line_that_is_not_ready_edits_nothing(
    client,
    auth_headers,
    lineas,
    responder,
    waha,
    db,
    cambio,
    dice,
):
    m = _mensaje(db, lineas["general"])
    waha.update(cambio)
    r = _editar(client, auth_headers, m)
    assert r.status_code == 409 and dice in r.json()["detail"] and "envi" not in r.json()["detail"]
    assert waha["pedidos"] == [] and _intacto(db, m)
    assert db.query(WhatsappEnvio).count() == 0


def test_whatsapp_refusing_leaves_the_original(client, auth_headers, lineas, responder, waha, db):
    m = _mensaje(db, lineas["general"])
    waha["falla"] = 422
    r = _editar(client, auth_headers, m)
    assert r.status_code == 502 and "codigo" not in r.json() and "quedó como estaba" in r.json()["detail"]
    assert _intacto(db, m)


@pytest.mark.parametrize("fallo,status", [({"falla": 500}, 502), ({"excepcion": httpx.ReadTimeout}, 504)])
def test_no_clear_answer_says_it_may_have_been_edited(
    client,
    auth_headers,
    lineas,
    responder,
    waha,
    db,
    active_user,
    fallo,
    status,
):
    m = _mensaje(db, lineas["general"])
    waha.update(fallo)
    r = _editar(client, auth_headers, m)
    assert (r.status_code, r.json()["codigo"]) == (status, "envio_incierto")
    assert "puede haberse editado" in r.json()["detail"]
    db.refresh(m)
    assert (m.body, m.edited_at) == (VIEJO, None)
    fila = db.query(Auditoria).one()  # if it was made, the webhook brings it without saying who
    assert (fila.usuario_id, fila.valores_anteriores) == (active_user.id, {"texto": VIEJO})
    assert (fila.valores_nuevos["texto"], fila.valores_nuevos["incierto"]) == (NUEVO, True)


@pytest.mark.parametrize("fallo,status", [(500, 502), ("timeout", 504)])
def test_a_line_that_cannot_be_read_edits_nothing(client, auth_headers, lineas, responder, waha, db, fallo, status):
    m = _mensaje(db, lineas["general"])
    waha["sesion_falla"] = fallo
    r = _editar(client, auth_headers, m)
    assert r.status_code == status and "codigo" not in r.json()
    assert waha["pedidos"] == [] and _intacto(db, m)


def test_another_sellers_customer_is_asked_first(
    client,
    auth_headers,
    lineas,
    responder,
    waha,
    db,
    monkeypatch,
):
    from app.services.whatsapp import envios

    monkeypatch.setattr(envios, "cliente_de_otro_vendedor", lambda *_a, **_k: "Ana")
    m = _mensaje(db, lineas["general"])
    r = _editar(client, auth_headers, m)
    assert (r.status_code, r.json()["codigo"], r.json()["vendedor"]) == (409, "cliente_de_otro_vendedor", "Ana")
    assert waha["pedidos"] == []
    assert _editar(client, auth_headers, m, confirmar_cliente_ajeno=True).status_code == 200


@pytest.mark.parametrize("texto", ["", "   ", "x" * 4097])
def test_empty_or_oversized_text_is_refused(client, auth_headers, lineas, responder, waha, db, texto):
    assert _editar(client, auth_headers, _mensaje(db, lineas["general"]), texto).status_code == 422
    assert waha["pedidos"] == []
