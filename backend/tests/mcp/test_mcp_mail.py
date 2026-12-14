"""Mail E7 (handoffs/mail-imap-plan.md §2): each user's MCP reaches only their assigned mailboxes. It reads (lectura
entries), drafts (`mail_borrador`, mail.ver) and sends (`mail_enviar`), the last only with the mail write permission
(owner: "cuando esté activado el permiso de escribir, eso quedaría habilitado"), not the MCP pricing write scope. Both go through the app's own endpoints as the user, marked origen 'mcp'. Invented data."""

from __future__ import annotations

import json

import anyio
import pytest

from app.mcp import lectura, loopback, tools
from app.mcp import mail as mcp_mail


@pytest.fixture()
def escritos(monkeypatch):
    pedidos = []
    respuestas = {}

    async def send_write(method, path, params, body, headers):
        pedidos.append((method, path, body, "Authorization" in headers))
        status, cuerpo = respuestas.get(path, (200, {"ok": True}))
        return status, json.dumps(cuerpo).encode()

    monkeypatch.setattr(loopback, "send_write", send_write)
    return pedidos, respuestas


def _correr(nombre: str, args: dict):
    spec = next(s for s in mcp_mail.SPECS if s.name == nombre)
    return anyio.run(spec.runner, None, args, "ana")


def test_the_mail_reads_are_lectura_entries_behind_mail_ver():
    for clave in ("crm_mail_mis_buzones", "crm_mail_mensajes", "crm_mail_mensaje", "crm_mail_borradores"):
        assert lectura.LECTURA[clave].permiso_ui == ("mail.ver",)
    assert "/api/mail/buzones" in tools.EXCLUDED_ROUTES  # the owner's ABM never reaches an assistant


def test_a_draft_is_saved_as_the_user_marked_mcp(escritos):
    pedidos, respuestas = escritos
    respuestas["/api/mail/borradores"] = (201, {"id": 9, "origen": "mcp"})
    r = _correr("mail_borrador", {"buzon_id": 1, "para": ["c@example.org"], "asunto": "Hola", "cuerpo": "Texto"})
    assert r == {"id": 9, "origen": "mcp"}
    assert pedidos == [
        (
            "POST",
            "/api/mail/borradores",
            {"buzon_id": 1, "para": ["c@example.org"], "cc": [], "asunto": "Hola", "cuerpo": "Texto", "origen": "mcp"},
            True,
        )
    ]


def test_sending_without_the_write_permission_is_denied(escritos):
    pedidos, respuestas = escritos
    respuestas["/api/mail/enviar"] = (403, {"error": {"message": "Permiso insuficiente: mail.escribir"}})
    with pytest.raises(tools.ToolCallError) as e:
        _correr("mail_enviar", {"buzon_id": 1, "para": ["c@example.org"], "asunto": "Hola", "cuerpo": "x"})
    assert e.value.status == "denied" and "mail.escribir" in str(e.value)
    assert pedidos[0][2]["origen"] == "mcp"


def test_a_draft_is_sent_by_its_id_and_missing_fields_are_refused(escritos):
    pedidos, _ = escritos
    _correr("mail_enviar", {"borrador_id": 9})
    assert pedidos[-1][1:3] == ("/api/mail/enviar", {"borrador_id": 9, "origen": "mcp"})
    with pytest.raises(tools.ToolCallError):
        _correr("mail_enviar", {"asunto": "sin destinatario"})


def test_the_mail_tools_are_their_own_catalog():
    assert mcp_mail.NAMES == {"mail_borrador", "mail_enviar"}
    assert not mcp_mail.NAMES & {s.name for s in tools.CATALOG}  # not screen reads: no parity contract


def test_the_endpoints_keep_the_mcp_origin(client, db, auth_headers, rol_ventas, grant_permiso, active_user):
    from cryptography.fernet import Fernet

    from app.core.config import settings
    from app.core.secretos import cifrador_mail
    from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion

    settings.MAIL_CREDENTIALS_KEYS = Fernet.generate_key().decode()
    try:
        grant_permiso(rol_ventas, "mail.ver")
        b = MailBuzon(
            direccion="ana@example.com",
            nombre="Ana",
            imap_host="i.example.com",
            imap_puerto=993,
            smtp_host="s.example.com",
            smtp_puerto=465,
            usuario="ana",
            password_cifrada=cifrador_mail().cifrar("x"),
        )
        db.add(b)
        db.flush()
        db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=active_user.id))
        db.commit()
        r = client.post(
            "/api/mail/borradores",
            json={"buzon_id": b.id, "para": ["c@example.org"], "origen": "mcp"},
            headers=auth_headers,
        )
        assert r.status_code == 201, r.text
        assert r.json()["origen"] == "mcp"
    finally:
        settings.MAIL_CREDENTIALS_KEYS = None
