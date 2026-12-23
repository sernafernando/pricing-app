"""Mail E7 (handoffs/mail-imap-plan.md §2): each user's MCP reaches only their assigned mailboxes. It reads through
lectura entries; drafting (`mail_borrador`) and sending (`mail_enviar`) are AI writes (owner 14/12: "cuando esté
activado el permiso de escribir"): they pass EVERY write gate, the pricing.write scope, mcp.escribir, the kill switch
/ "Acciones IA", and then the endpoint's own mail.ver / mail.escribir. The origin 'mcp' is set by the server from
the loopback token, never taken from the request. Invented data."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.mcp import lectura, tools
from app.mcp import mail as mcp_mail
from app.mcp.write import tools as write_tools
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_envio import MailBorrador, MailEnvio
from app.services.mail import envio
from tests.mcp.conftest import WRITE_SCOPE, call_tool, connect, rpc, tool_text

PARA = {"para": ["cliente@example.org"], "asunto": "Hola", "cuerpo": "Texto"}


def _buzon(db, usuario_id: int, direccion: str = "ana@example.com") -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre="Ana",
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=cifrador_mail().cifrar("x"),
    )
    db.add(b)
    db.flush()
    db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=usuario_id))
    db.commit()
    return b


@pytest.fixture()
def enviados(monkeypatch) -> list:
    salida: list = []
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())
    monkeypatch.setattr(envio, "enviar_smtp", lambda *a: salida.append(a))
    monkeypatch.setattr(envio, "copiar_a_enviados", lambda *a: None)
    return salida


@pytest.fixture()
def buzon(db, writer, enviados) -> MailBuzon:
    return _buzon(db, writer.id)


@pytest.fixture()
def mail_permisos(rol_admin, grant_permiso):
    grant_permiso(rol_admin, "mail.ver")
    grant_permiso(rol_admin, "mail.escribir")


def test_the_reads_are_lectura_entries_and_the_writes_are_write_tools():
    for clave in ("crm_mail_mis_buzones", "crm_mail_mensajes", "crm_mail_mensaje", "crm_mail_borradores"):
        assert lectura.LECTURA[clave].permiso_ui == ("mail.ver",)
    assert "/api/mail/buzones" in tools.EXCLUDED_ROUTES  # the owner's ABM never reaches an assistant
    assert mcp_mail.NAMES == {"mail_borrador", "mail_enviar"} and mcp_mail.NAMES <= write_tools.NAMES
    enviar = write_tools.ANNOTATIONS["mail_enviar"].model_dump(by_alias=True)
    assert (enviar["readOnlyHint"], enviar["destructiveHint"], enviar["idempotentHint"]) == (False, True, False)
    assert write_tools.ANNOTATIONS["mail_borrador"].model_dump(by_alias=True)["readOnlyHint"] is False


def test_a_read_only_connection_neither_lists_nor_runs_them(
    mcp_client, mcp_user, write_enabled, mail_permisos, enviados, db
):
    # The scope follows the user's permission: without mcp.escribir the token is pricing.read only.
    b = _buzon(db, mcp_user.id)
    conn = connect(mcp_client, mcp_user)
    listadas = {t["name"] for t in rpc(mcp_client, conn.headers, "tools/list").json()["result"]["tools"]}
    assert not listadas & mcp_mail.NAMES
    result = call_tool(mcp_client, conn.headers, "mail_enviar", {"buzon_id": b.id, **PARA})
    assert result["isError"] is True and "solo lectura" in tool_text(result)
    assert enviados == []


def test_the_kill_switch_stops_them(mcp_client, writer, write_enabled, mail_permisos, buzon, enviados, monkeypatch):
    monkeypatch.setattr(settings, "MCP_WRITE_KILL_SWITCH", True)
    conn = connect(mcp_client, writer, scope=WRITE_SCOPE)
    result = call_tool(mcp_client, conn.headers, "mail_enviar", {"buzon_id": buzon.id, **PARA})
    assert result["isError"] is True and "deshabilitada" in tool_text(result)
    assert enviados == []


def test_without_mcp_escribir_they_are_denied(mcp_client, mcp_user, write_enabled, mail_permisos, db, enviados):
    b = _buzon(db, mcp_user.id)
    conn = connect(mcp_client, mcp_user, scope=WRITE_SCOPE)
    result = call_tool(mcp_client, conn.headers, "mail_borrador", {"buzon_id": b.id, **PARA})
    # Without mcp.escribir the connection gets no write scope, and the guard would refuse it anyway.
    assert result["isError"] is True
    assert "solo lectura" in tool_text(result) or "mcp.escribir" in tool_text(result)
    assert db.query(MailBorrador).count() == 0


def test_without_mail_escribir_the_endpoint_refuses_the_send(
    mcp_client, writer, write_enabled, rol_admin, grant_permiso, buzon, enviados
):
    grant_permiso(rol_admin, "mail.ver")
    conn = connect(mcp_client, writer, scope=WRITE_SCOPE)
    result = call_tool(mcp_client, conn.headers, "mail_enviar", {"buzon_id": buzon.id, **PARA})
    assert result["isError"] is True and "mail.escribir" in tool_text(result)
    assert enviados == []


def test_with_every_gate_open_it_drafts_and_sends_marked_mcp_by_the_server(
    mcp_client, writer, write_enabled, mail_permisos, buzon, enviados, db
):
    conn = connect(mcp_client, writer, scope=WRITE_SCOPE)
    borrador = call_tool(mcp_client, conn.headers, "mail_borrador", {"buzon_id": buzon.id, **PARA})
    assert borrador["isError"] is False, tool_text(borrador)
    (fila,) = db.query(MailBorrador).all()
    assert fila.origen == "mcp"
    enviado = call_tool(mcp_client, conn.headers, "mail_enviar", {"borrador_id": fila.id})
    assert enviado["isError"] is False, tool_text(enviado)
    assert len(enviados) == 1
    (registro,) = db.query(MailEnvio).all()
    assert registro.origen == "mcp"


def test_the_audit_log_never_names_the_hidden_recipients(
    mcp_client, mcp_user, rol_admin, grant_permiso, buzon, mail_permisos, enviados, db
):
    """Review of #2838: the row says only how many there were. Without the mailbox there is no row at all."""
    ocultos = ["jefe@example.org", "archivo@example.org"]
    envio.enviar(
        db, mcp_user.id, buzon, para=PARA["para"], cc=[], asunto="Hola", cuerpo="Texto", origen="ui", bcc=ocultos
    )
    grant_permiso(rol_admin, "productos.ver_auditoria")
    conn = connect(mcp_client, mcp_user)
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "auditoria", "argumentos": {}})
    assert result["isError"] is False, tool_text(result)
    texto = tool_text(result)
    assert '"bcc_count":2' in texto.replace(" ", "")
    assert not any(d in texto for d in ocultos)

    db.query(MailBuzonAsignacion).delete()
    db.commit()
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "auditoria", "argumentos": {}})
    assert result["isError"] is False, tool_text(result)
    assert '"total":0' in tool_text(result).replace(" ", "")
    assert "cliente@example.org" not in tool_text(result) and "Hola" not in tool_text(result)


def test_the_screen_cannot_claim_to_be_the_ai(
    client, db, auth_headers, rol_ventas, grant_permiso, active_user, enviados
):
    grant_permiso(rol_ventas, "mail.ver")
    b = _buzon(db, active_user.id, "b@example.com")
    url = "/api/mail/borradores"
    assert client.post(url, json={"buzon_id": b.id, **PARA, "origen": "mcp"}, headers=auth_headers).status_code == 422
    r = client.post(url, json={"buzon_id": b.id, **PARA}, headers=auth_headers)
    assert r.status_code == 201 and r.json()["origen"] == "ui"


def test_the_write_layer_itself_requires_mcp_escribir(mcp_user, db, enviados, write_enabled, monkeypatch):
    """Even with a write-scoped token, the guard reads mcp.escribir fresh from the database."""
    import anyio

    from app.mcp.write.context import ORIGEN_MCP, WriteContext, WriteError

    monkeypatch.setattr("app.mcp.write.tools.in_db", lambda fn, ctx: _sync(fn, db, ctx))
    ctx = WriteContext(
        mcp_user.id, mcp_user.username, None, "Cliente", ORIGEN_MCP, scopes=("pricing.read", "pricing.write")
    )
    from app.main import app

    herramienta = mcp_mail.build(app.openapi())["mail_borrador"]
    with pytest.raises(WriteError) as e:
        anyio.run(write_tools.run, herramienta, {"buzon_id": 1, **PARA}, ctx)
    assert e.value.code == "denegada" and "mcp.escribir" in e.value.message


async def _sync(fn, db, ctx):
    return fn(db, ctx)
