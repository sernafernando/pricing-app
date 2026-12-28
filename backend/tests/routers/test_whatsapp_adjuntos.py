"""Attach and forward from the WhatsApp inbox (owner 22/12: "no se puede reenviar msj", "no se pueden adjuntar ni
archivos ni documentos"), plus quotes that work like WhatsApp ("tiene que funcionar como whatsapp").

- `POST /api/whatsapp/chats/{id}/adjuntos` (multipart): one file, optional caption and quote, from the chat's own
  line through WAHA `sendImage` (photos) or `sendFile` (anything else). Same rules as the text send (W1):
  `whatsapp.responder`, the user's line, idempotent by `client_id`, audited. The sent file is cached at once, so the
  thread shows it without asking WAHA.
- `POST /api/whatsapp/mensajes/{id}/reenviar`: a message the user reads, to one or more chats he may write to; text
  through `sendText`, media re-sent from our cache (WAHA GOWS has no `forwardMessage`). One result per chat.
- Quotes: a quote of a photo without caption says what it is; a quote of a message we never stored shows the text
  WhatsApp sent along with the reply (`replyTo.body`).

WAHA is a fake behind httpx.MockTransport. Invented numbers, names and files."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone

ADJUNTOS = "/api/whatsapp/chats/{}/adjuntos"
REENVIAR = "/api/whatsapp/mensajes/{}/reenviar"
MENSAJES = "/api/whatsapp/chats/{}/mensajes"
MEDIA = "/api/whatsapp/mensajes/{}/media"
BETO, ANA = 31, 30
AHORA = datetime.now(timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.4\n% factura de prueba\n%%EOF\n"


@pytest.fixture()
def waha(monkeypatch, tmp_path):
    """A fake WAHA for sends and media. `pedidos`: every POST (path, body); `descargas`: every media GET;
    `falla`: HTTP status every send answers."""
    import httpx

    from app.core.config import settings
    from app.services import whatsapp_media
    from app.services.whatsapp import envios

    estado = {"pedidos": [], "descargas": [], "falla": None}

    def responder(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            if "/messages/" in request.url.path:
                estado["descargas"].append(request.url.path)
                return httpx.Response(200, json={"id": "x", "hasMedia": True, "media": None})
            return httpx.Response(
                200,
                json={"name": request.url.path.split("/")[-1], "status": "WORKING", "me": {"id": "5491100000860@c.us"}},
            )
        cuerpo = json.loads(request.content)
        estado["pedidos"].append((request.url.path, cuerpo))
        if estado["falla"]:
            return httpx.Response(estado["falla"], json={"error": "boom"})
        n = len(estado["pedidos"])
        return httpx.Response(
            201,
            json={
                "id": f"true_{cuerpo['chatId']}_ENVIO{n}",
                "timestamp": int(AHORA.timestamp()),
                "fromMe": True,
                "ack": 1,
            },
        )

    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setattr(envios, "_transporte", lambda: httpx.MockTransport(responder))
    monkeypatch.setattr(whatsapp_media, "_transporte", lambda: httpx.MockTransport(responder))
    return estado


@pytest.fixture()
def lineas(db):
    """One chat on: the shared line (two customers), Beto's own line and Ana's own line."""
    phones = {
        "general": WhatsappPhone(session="Ventas_Prueba", label="General", active=True, numero="5491100000860"),
        "general2": None,
        "beto": WhatsappPhone(session="Beto_Prueba", label="Beto", sm_id=BETO, active=True, numero="5491100000860"),
        "ana": WhatsappPhone(session="Ana_Prueba", label="Ana", sm_id=ANA, active=True, numero="5491100000860"),
    }
    for p in phones.values():
        if p is not None:
            db.add(p)
    db.flush()
    phones["general2"] = phones["general"]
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


def _adjuntar(
    client, headers, chat, contenido=PNG, nombre="foto.png", tipo="image/png", client_id="a-0001-abcd", **form
):
    datos = {"client_id": client_id, **{k: str(v) for k, v in form.items()}}
    return client.post(
        ADJUNTOS.format(chat.id), headers=headers, data=datos, files={"archivo": (nombre, contenido, tipo)}
    )


def _mensaje(db, chat, waha_id, **extra):
    extra.setdefault("has_media", False)  # the column's server default is Postgres-only
    m = WhatsappMessage(waha_id=waha_id, phone_id=chat.phone_id, chat_id=chat.id, ts=AHORA, from_me=False, **extra)
    db.add(m)
    db.commit()
    return m


# --- attach ---


def test_a_photo_goes_through_send_image_with_its_caption(client, auth_headers, lineas, responder, waha):
    chat = lineas["general"]
    r = _adjuntar(client, auth_headers, chat, texto="Te paso la foto")
    assert r.status_code == 201, r.text
    ((path, cuerpo),) = waha["pedidos"]
    assert path == "/api/sendImage"
    assert cuerpo == {
        "session": "Ventas_Prueba",
        "chatId": chat.jid,
        "caption": "Te paso la foto",
        "file": {"mimetype": "image/png", "filename": "foto.png", "data": base64.b64encode(PNG).decode()},
    }


def test_a_document_goes_through_send_file(client, auth_headers, lineas, responder, waha):
    r = _adjuntar(client, auth_headers, lineas["general"], contenido=PDF, nombre="factura.pdf", tipo="application/pdf")
    assert r.status_code == 201, r.text
    ((path, cuerpo),) = waha["pedidos"]
    assert path == "/api/sendFile"
    assert cuerpo["file"]["filename"] == "factura.pdf" and "caption" not in cuerpo


def test_the_sent_file_shows_in_the_thread_like_received_media(client, auth_headers, lineas, responder, waha, db):
    chat = lineas["general"]
    body = _adjuntar(client, auth_headers, chat, texto="Te paso la foto").json()
    m = db.query(WhatsappMessage).one()
    assert (m.from_me, m.has_media, m.kind, m.media_mimetype, m.media_size, m.body) == (
        True,
        True,
        "imageMessage",
        "image/png",
        len(PNG),
        "Te paso la foto",
    )
    assert (body["id"], body["tiene_media"], body["media_tipo"], body["texto"]) == (
        m.id,
        True,
        "image/png",
        "Te paso la foto",
    )
    assert client.get(MENSAJES.format(chat.id), headers=auth_headers).json()["items"] == [body]
    archivo = client.get(MEDIA.format(m.id), headers=auth_headers)
    assert archivo.status_code == 200 and archivo.content == PNG
    assert waha["descargas"] == []  # cached when sent: WAHA is never asked for it


def test_a_file_can_quote_a_message(client, auth_headers, lineas, responder, waha, db):
    chat = lineas["general"]
    citado = _mensaje(db, chat, "false_5491100000000@c.us_CITADO1", body="¿Tenés factura?")
    r = _adjuntar(client, auth_headers, chat, contenido=PDF, nombre="f.pdf", tipo="application/pdf", cita_id=citado.id)
    assert r.status_code == 201, r.text
    assert waha["pedidos"][0][1]["reply_to"] == "false_5491100000000@c.us_CITADO1"
    assert r.json()["cita"] == {"de_mi": False, "texto": "¿Tenés factura?", "media_tipo": None}


def test_a_file_over_the_limit_is_refused_before_waha(client, auth_headers, lineas, responder, waha, monkeypatch, db):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_MAX_MB", 1)
    r = _adjuntar(
        client,
        auth_headers,
        lineas["general"],
        contenido=b"x" * (1024 * 1024 + 1),
        nombre="g.bin",
        tipo="application/octet-stream",
    )
    assert r.status_code == 413
    assert waha["pedidos"] == [] and db.query(WhatsappEnvio).count() == 0


def test_an_empty_file_is_refused(client, auth_headers, lineas, responder, waha):
    assert _adjuntar(client, auth_headers, lineas["general"], contenido=b"").status_code == 422
    assert waha["pedidos"] == []


def test_attach_needs_whatsapp_responder_and_the_users_line(
    client, auth_headers, lineas, rol_ventas, grant_permiso, active_user, db, waha
):
    grant_permiso(rol_ventas, "whatsapp.ver")
    assert _adjuntar(client, auth_headers, lineas["general"]).status_code == 403
    grant_permiso(rol_ventas, "whatsapp.responder")
    active_user.sm_id = BETO
    db.commit()
    assert _adjuntar(client, auth_headers, lineas["ana"]).status_code == 404  # another seller's line: not even read
    assert waha["pedidos"] == []


def test_attach_is_idempotent_by_client_id(client, auth_headers, lineas, responder, waha, db):
    primero = _adjuntar(client, auth_headers, lineas["general"])
    segundo = _adjuntar(client, auth_headers, lineas["general"])
    assert (primero.status_code, segundo.status_code) == (201, 200)
    assert segundo.json() == primero.json()
    otro = _adjuntar(client, auth_headers, lineas["general"], contenido=PDF, nombre="f.pdf", tipo="application/pdf")
    assert otro.status_code == 409  # the same client_id for another file never sends
    assert len(waha["pedidos"]) == 1


def test_attach_is_audited(client, auth_headers, lineas, responder, waha, db):
    _adjuntar(client, auth_headers, lineas["general"], contenido=PDF, nombre="f.pdf", tipo="application/pdf")
    fila = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_ENVIADO).one()
    assert fila.valores_nuevos["adjunto"] == {"mimetype": "application/pdf", "bytes": len(PDF)}


def test_a_refused_send_stores_nothing_and_may_retry(client, auth_headers, lineas, responder, waha, db):
    waha["falla"] = 400
    assert _adjuntar(client, auth_headers, lineas["general"]).status_code == 502
    assert db.query(WhatsappMessage).count() == 0
    waha["falla"] = None
    assert _adjuntar(client, auth_headers, lineas["general"]).status_code == 201


# --- forward ---


def _reenviar(client, headers, mensaje, chats, client_id="r-0001-abcd", confirmar=()):
    return client.post(
        REENVIAR.format(mensaje.id),
        headers=headers,
        json={"chat_ids": [c.id for c in chats], "client_id": client_id, "confirmar_cliente_ajeno": list(confirmar)},
    )


def test_forwards_a_text_to_several_chats_from_each_chats_line(client, auth_headers, lineas, responder, waha, db):
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO1", body="Precio lista 1234")
    r = _reenviar(client, auth_headers, origen, [lineas["general2"], lineas["beto"]])
    assert r.status_code == 200, r.text
    assert [(p, c["session"], c["chatId"], c["text"]) for p, c in waha["pedidos"]] == [
        ("/api/sendText", "Ventas_Prueba", lineas["general2"].jid, "Precio lista 1234"),
        ("/api/sendText", "Beto_Prueba", lineas["beto"].jid, "Precio lista 1234"),
    ]
    resultados = r.json()["resultados"]
    assert [(x["chat_id"], x["estado"]) for x in resultados] == [
        (lineas["general2"].id, "enviado"),
        (lineas["beto"].id, "enviado"),
    ]
    assert resultados[0]["mensaje"]["texto"] == "Precio lista 1234"


def test_forwards_media_from_our_cache_without_downloading_it_again(client, auth_headers, lineas, responder, waha, db):
    from app.services import whatsapp_media

    origen = _mensaje(
        db,
        lineas["general"],
        "false_x_FOTO1",
        has_media=True,
        kind="imageMessage",
        media_mimetype="image/png",
        body="Mirá",
    )
    whatsapp_media.guardar(origen.waha_id, PNG, "image/png")
    r = _reenviar(client, auth_headers, origen, [lineas["beto"]])
    assert r.status_code == 200, r.text
    ((path, cuerpo),) = waha["pedidos"]
    assert path == "/api/sendImage"
    assert cuerpo["file"]["data"] == base64.b64encode(PNG).decode() and cuerpo["caption"] == "Mirá"
    assert waha["descargas"] == []
    enviado = db.query(WhatsappMessage).filter(WhatsappMessage.chat_id == lineas["beto"].id).one()
    assert (enviado.has_media, enviado.media_mimetype) == (True, "image/png")


def test_media_whatsapp_no_longer_has_is_refused_before_any_send(client, auth_headers, lineas, responder, waha, db):
    origen = _mensaje(
        db, lineas["general"], "false_x_FOTO2", has_media=True, kind="imageMessage", media_mimetype="image/png"
    )
    r = _reenviar(client, auth_headers, origen, [lineas["beto"]])
    assert r.status_code == 410
    assert waha["pedidos"] == []


def test_forward_needs_a_message_the_user_reads(client, auth_headers, lineas, responder, waha, db):
    ajeno = _mensaje(db, lineas["ana"], "false_x_ANA1", body="Hola")
    assert _reenviar(client, auth_headers, ajeno, [lineas["general"]]).status_code == 404
    assert waha["pedidos"] == []


def test_forward_needs_whatsapp_responder(client, auth_headers, lineas, rol_ventas, grant_permiso, waha, db):
    grant_permiso(rol_ventas, "whatsapp.ver")
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO2", body="Hola")
    assert _reenviar(client, auth_headers, origen, [lineas["general2"]]).status_code == 403


def test_a_chat_the_user_may_not_write_to_fails_alone(client, auth_headers, lineas, responder, waha, db):
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO3", body="Hola")
    r = _reenviar(client, auth_headers, origen, [lineas["ana"], lineas["beto"]])
    assert r.status_code == 200
    assert [(x["estado"], x.get("status")) for x in r.json()["resultados"]] == [("error", 404), ("enviado", None)]
    assert len(waha["pedidos"]) == 1


def test_a_deleted_or_empty_message_is_not_forwarded(client, auth_headers, lineas, responder, waha, db):
    borrado = _mensaje(db, lineas["general"], "false_x_BORRADO", body="Hola", revoked_at=AHORA)
    assert _reenviar(client, auth_headers, borrado, [lineas["beto"]]).status_code == 422
    assert waha["pedidos"] == []


def test_forward_replays_by_client_id(client, auth_headers, lineas, responder, waha, db):
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO4", body="Hola")
    primero = _reenviar(client, auth_headers, origen, [lineas["beto"]])
    segundo = _reenviar(client, auth_headers, origen, [lineas["beto"]])
    assert primero.json()["resultados"][0]["mensaje"] == segundo.json()["resultados"][0]["mensaje"]
    assert len(waha["pedidos"]) == 1


def test_forward_asks_before_writing_to_another_sellers_customer(client, auth_headers, lineas, responder, waha, db):
    from app.models.cliente_contacto import ClienteVendedor
    from app.models.tb_customer import TBCustomer
    from app.models.tb_salesman import TBSalesman
    from app.core.security import get_password_hash
    from app.models.usuario import AuthProvider, RolUsuario, Usuario

    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=ANA, sm_name="ANA VENTAS"),
            TBCustomer(comp_id=1, cust_id=100, cust_name="FERRETERIA EL TALLER SRL", sm_id=10),
            ClienteVendedor(cust_id=100, sm_id=ANA),
            Usuario(
                username="ana",
                email="ana@example.com",
                nombre="Ana",
                password_hash=get_password_hash("x"),
                rol=RolUsuario.VENTAS,
                auth_provider=AuthProvider.LOCAL,
                activo=True,
                sm_id=ANA,
            ),
        ]
    )
    destino = lineas["general2"]
    destino.cust_id, destino.link_status = 100, "vinculado"
    db.commit()
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO5", body="Hola")
    r = _reenviar(client, auth_headers, origen, [destino])
    (x,) = r.json()["resultados"]
    assert (x["estado"], x["codigo"], x["vendedor"]) == ("error", "cliente_de_otro_vendedor", "ANA VENTAS")
    assert waha["pedidos"] == []
    r = _reenviar(client, auth_headers, origen, [destino], confirmar=[destino.id])
    assert r.json()["resultados"][0]["estado"] == "enviado"


def test_forward_is_audited_with_its_source(client, auth_headers, lineas, responder, waha, db):
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO6", body="Hola")
    _reenviar(client, auth_headers, origen, [lineas["beto"]])
    fila = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_MENSAJE_ENVIADO).one()
    assert fila.valores_nuevos["reenvio_de"] == origen.id


# --- quotes ---


def test_a_quote_of_a_photo_without_caption_says_its_type(client, auth_headers, lineas, responder, waha, db):
    chat = lineas["general"]
    _mensaje(db, chat, "false_x_FOTO3", has_media=True, kind="imageMessage", media_mimetype="image/jpeg")
    _mensaje(db, chat, "true_x_RESP1", body="Sí, ese", reply_to_waha_id="false_x_FOTO3")
    items = client.get(MENSAJES.format(chat.id), headers=auth_headers).json()["items"]
    assert items[-1]["cita"] == {"de_mi": False, "texto": None, "media_tipo": "image/jpeg"}


def test_a_quote_of_a_message_we_never_stored_shows_whatsapps_text(client, auth_headers, lineas, responder, waha, db):
    chat = lineas["general"]
    _mensaje(db, chat, "false_x_RESP2", body="Respuesta", reply_to_waha_id="VIEJO1", reply_to_body="Mensaje viejo")
    items = client.get(MENSAJES.format(chat.id), headers=auth_headers).json()["items"]
    assert items[-1]["cita"] == {"de_mi": None, "texto": "Mensaje viejo", "media_tipo": None}


def test_the_quoted_text_whatsapp_sends_is_mapped():
    from app.services.whatsapp.messages import map_message

    raw = {
        "id": "false_5491100000000@c.us_R1",
        "timestamp": 1_766_000_000,
        "from": "5491100000000@c.us",
        "body": "Respuesta",
        "replyTo": {"id": "Q1", "body": "Lo citado"},
    }
    m = map_message(raw, {})
    assert (m.reply_to_waha_id, m.reply_to_body) == ("Q1", "Lo citado")


def test_the_media_cache_file_is_written_where_media_reads_it(waha):
    from app.core.config import settings
    from app.services import whatsapp_media

    whatsapp_media.guardar("true_x_Y", PDF, "application/pdf")
    assert sum(1 for p in Path(settings.WHATSAPP_MEDIA_DIR).iterdir() if not p.name.startswith(".")) == 2


def test_a_mimetype_the_browser_makes_up_falls_back_to_the_files_name(
    client, auth_headers, lineas, responder, waha, db
):
    tipo = "application/" + "x" * 120
    r = _adjuntar(client, auth_headers, lineas["general"], contenido=PDF, nombre="factura.pdf", tipo=tipo)
    assert r.status_code == 201, r.text
    assert waha["pedidos"][0][1]["file"]["mimetype"] == "application/pdf"
    assert db.query(WhatsappMessage).one().media_mimetype == "application/pdf"


def test_a_forward_stops_starting_sends_after_its_deadline(
    client, auth_headers, lineas, responder, waha, db, monkeypatch
):
    from app.services.whatsapp import envios

    monkeypatch.setattr(envios, "PLAZO_REENVIO", 0.0)
    origen = _mensaje(db, lineas["general"], "false_x_TEXTO7", body="Hola")
    r = _reenviar(client, auth_headers, origen, [lineas["general2"], lineas["beto"]])
    assert [(x["estado"], x.get("status")) for x in r.json()["resultados"]] == [("enviado", None), ("error", 504)]
    assert len(waha["pedidos"]) == 1  # the second chat got nothing: safe to retry


def test_the_chat_says_how_large_a_file_may_be(client, auth_headers, lineas, responder, waha, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_MAX_MB", 12)
    detalle = client.get(f"/api/whatsapp/chats/{lineas['general'].id}", headers=auth_headers).json()
    assert detalle["adjunto_max_mb"] == 12


def test_a_file_we_sent_is_forwarded_with_its_own_name(client, auth_headers, lineas, responder, waha, db):
    _adjuntar(client, auth_headers, lineas["general"], contenido=PDF, nombre="factura.pdf", tipo="application/pdf")
    origen = db.query(WhatsappMessage).one()
    r = _reenviar(client, auth_headers, origen, [lineas["beto"]])
    assert r.json()["resultados"][0]["estado"] == "enviado"
    assert waha["pedidos"][-1][1]["file"]["filename"] == "factura.pdf"


# --- the proxy's body cap (review #2821 B1): nginx answers its own HTML 413 above it ---


def _tope_nginx_api_mb() -> int:
    import re

    conf = (Path(__file__).resolve().parents[3] / "deploy" / "nginx" / "pricing-app.conf").read_text()
    bloque = conf[conf.index("location /api") :]
    return int(re.search(r"client_max_body_size\s+(\d+)[mM];", bloque).group(1))


def test_the_attach_limit_stays_under_the_proxys_body_cap():
    from app.core.config import settings

    # strictly under: the multipart envelope (boundaries, caption, client_id) rides on top of the file
    assert settings.WHATSAPP_ADJUNTO_MAX_MB < _tope_nginx_api_mb()


def test_the_chat_advertises_the_attach_limit_not_the_media_one(client, auth_headers, lineas, responder, waha):
    from app.core.config import settings

    detalle = client.get(f"/api/whatsapp/chats/{lineas['general'].id}", headers=auth_headers).json()
    assert detalle["adjunto_max_mb"] == min(settings.WHATSAPP_ADJUNTO_MAX_MB, settings.WHATSAPP_MEDIA_MAX_MB)
    assert detalle["adjunto_max_mb"] < _tope_nginx_api_mb()


def test_a_file_over_the_attach_limit_is_refused_even_under_the_media_one(
    client, auth_headers, lineas, responder, waha, monkeypatch, db
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WHATSAPP_ADJUNTO_MAX_MB", 1)
    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_MAX_MB", 25)
    r = _adjuntar(
        client,
        auth_headers,
        lineas["general"],
        contenido=b"x" * (1024 * 1024 + 1),
        nombre="g.bin",
        tipo="application/octet-stream",
    )
    assert r.status_code == 413 and "El archivo supera 1 MB" in r.text
    assert waha["pedidos"] == [] and db.query(WhatsappEnvio).count() == 0
