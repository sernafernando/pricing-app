"""The WAHA key Pricing uses is an admin key, so every request to WAHA goes through one allowlist (owner, W1): the
GET paths the read client uses plus the sender's `POST /api/sendText`, `/api/sendImage` and `/api/sendFile` (owner
22/12: attachments). Anything else is refused before any network I/O.
`WahaClient` stays read-only: it has no way to POST."""

from __future__ import annotations

import inspect

import httpx
import pytest

from app.services.whatsapp import waha_client
from app.services.whatsapp.waha_client import WahaBloqueado, WahaClient
from app.services.whatsapp.waha_sender import WahaSender
from app.services.whatsapp.waha_vinculador import WahaVinculador


def _transporte(pedidos):
    def responder(request: httpx.Request) -> httpx.Response:
        pedidos.append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(201, json={"id": "true_1@c.us_X"})
        return httpx.Response(200, json=[])

    return httpx.MockTransport(responder)


@pytest.mark.parametrize(
    "metodo,ruta",
    [
        ("POST", "/api/sessions/Ventas_General/stop"),
        ("POST", "/api/sessions/Ventas_General/logout"),
        ("DELETE", "/api/sessions/Ventas_General"),
        ("POST", "/api/sessions"),
        ("PUT", "/api/sessions/Ventas_General"),
        ("POST", "/api/server/stop"),
        ("GET", "/api/sessions"),
        ("GET", "/api/sessions/Ventas_General/me"),
        ("PATCH", "/api/sessions/Ventas_General"),
        ("POST", "/api/sessions/Ventas_General/start"),
        ("POST", "/api/sessions/Ventas_General/restart"),
        ("GET", "/api/server/environment"),
        ("POST", "/api/sendVoice"),
        ("POST", "/api/forwardMessage"),
        ("POST", "/api/sendFile/extra"),
        ("POST", "/api/sendContactVcard/extra"),
        ("POST", "/api/Ventas_General/chats/all/messages"),
        ("GET", "/api/files/../server/stop"),
        ("PUT", "/api/Ventas_General/chats/5491100000001@c.us/messages/true_X/pin"),
        ("DELETE", "/api/Ventas_General/chats/5491100000001@c.us/messages/true_X"),
    ],
)
def test_requests_outside_the_allowlist_never_leave(metodo, ruta):
    pedidos = []
    for cliente in (
        WahaClient("http://waha.test", "clave", transport=_transporte(pedidos)),
        WahaSender("http://waha.test", "clave", transport=_transporte(pedidos)),
    ):
        with pytest.raises(WahaBloqueado):
            cliente._http.request(metodo, ruta)
    assert pedidos == []


def test_allowlisted_calls_still_go_through():
    pedidos = []
    cliente = WahaClient("http://waha.test", "clave", transport=_transporte(pedidos))
    cliente.messages_page("Ventas_General", since=None, limit=10, offset=0)
    cliente.lids("Ventas_General")
    cliente.contacts("Ventas_General")
    cliente._http.get("/api/Ventas_General/chats/5491100000001%40c.us/messages/true_X")
    cliente._http.get("/api/files/Ventas_General/archivo.jpeg")
    sender = WahaSender("http://waha.test", "clave", transport=_transporte(pedidos))
    sender.session_info("Ventas_General")
    sender.send_text("Ventas_General", "5491100000001@c.us", "Hola")
    sender.send_file("Ventas_General", "5491100000001@c.us", b"x", "image/png", "f.png")
    sender.send_file("Ventas_General", "5491100000001@c.us", b"x", "application/pdf", "f.pdf")
    sender.edit_text("Ventas_General", "5491100000001@c.us", "true_X", "Hola")
    sender.send_contacts("Ventas_General", "5491100000001@c.us", [("Diego Demo", "5491100000002")])
    assert [m for m, _ in pedidos] == ["GET"] * 6 + ["POST"] * 3 + ["PUT", "POST"]
    assert pedidos[5] == ("GET", "/api/sessions/Ventas_General")
    assert pedidos[6:9] == [("POST", "/api/sendText"), ("POST", "/api/sendImage"), ("POST", "/api/sendFile")]
    assert pedidos[9] == ("PUT", "/api/Ventas_General/chats/5491100000001@c.us/messages/true_X")
    assert pedidos[10] == ("POST", "/api/sendContactVcard")


def test_the_read_client_has_no_way_to_post():
    fuente = inspect.getsource(waha_client.WahaClient)
    assert ".post(" not in fuente and '"POST"' not in fuente
    assert not any(hasattr(WahaClient, n) for n in ("send_text", "edit_text", "send_contacts", "post", "_post", "send"))


def test_only_the_linking_client_reaches_the_session_actions():
    """Linking a phone needs start, restart, logout and the QR; nothing else of WAHA, and nobody else gets them."""
    pedidos = []
    cliente = WahaVinculador("http://waha.test", "clave", transport=_transporte(pedidos))
    for accion in ("start", "restart", "logout"):
        cliente._http.request("POST", f"/api/sessions/Ventas_General/{accion}")
    cliente._http.request("GET", "/api/Ventas_General/auth/qr")
    cliente._http.request("GET", "/api/sessions/Ventas_General")
    assert len(pedidos) == 5
    for metodo, ruta in [
        ("POST", "/api/sessions/Ventas_General/stop"),
        ("DELETE", "/api/sessions/Ventas_General"),
        ("POST", "/api/sessions"),
        ("GET", "/api/sessions"),
        ("POST", "/api/sendText"),
        ("GET", "/api/Ventas_General/chats/all/messages"),
        ("POST", "/api/Ventas_General/auth/request-code"),
        ("POST", "/api/sessions/a/b/logout"),
    ]:
        with pytest.raises(WahaBloqueado):
            cliente._http.request(metodo, ruta)
    for otro in (WahaClient, WahaSender):
        with pytest.raises(WahaBloqueado):
            otro("http://waha.test", "clave", transport=_transporte(pedidos))._http.get("/api/Ventas_General/auth/qr")
    assert len(pedidos) == 5
