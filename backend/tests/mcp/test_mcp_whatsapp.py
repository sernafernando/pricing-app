"""WhatsApp never reaches the MCP nor an export (whatsapp-familiar-plan F2): every /api/whatsapp GET is excluded from
the MCP with a reason, and only the known WhatsApp modules read the chat and message tables, so a new reader (an
export, an MCP tool, a report) has to be reviewed against the familiar-chat rule before it can exist."""

from __future__ import annotations

import re
from pathlib import Path

from app.main import app
from app.mcp import lectura, tools
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.whatsapp import WhatsappChat, WhatsappPhone
from tests.mcp.conftest import call_tool, connect, tool_text

APP = Path(__file__).resolve().parents[2] / "app"
LECTORES = re.compile(
    r"\b(WhatsappChat|WhatsappMessage|WhatsappEnvio|WhatsappFamiliar|WhatsappDerivacion"
    r"|whatsapp_chats|whatsapp_messages|whatsapp_envios|whatsapp_familiares|whatsapp_derivaciones)\b"
)
# The modules that read WhatsApp chats or messages: all of them apply `whatsapp_accesos.visible` / `oculto_familiar`,
# or they are the ingest, the models, or the customer's last contact (which always leaves familiar chats out).
CONOCIDOS = {
    "models/__init__.py",
    "models/whatsapp.py",
    "routers/crm_oportunidades.py",  # CRM opportunities: the origin chat id only through bandeja.legibles (visible)
    "models/crm_oportunidades.py",  # CRM opportunities: a foreign key to the origin chat, reads no chat data
    "models/crm_clasificacion.py",  # CRM item classes: a foreign key to the chat, reads no chat data
    "models/whatsapp_carpetas.py",  # folders and flags: a foreign key to the chat, reads no chat data
    "scripts/reparar_clientes_faltantes.py",  # its undo keeps a customer that has a chat: only whether one exists
    "services/anura/contacto_cliente.py",
    "services/whatsapp/derivar.py",
    "routers/whatsapp_bandeja.py",  # the inbox's cierre: reads the chat only after chat_legible (familiar out)
    "services/crm_clasificaciones.py",  # the shared cierre mark: the chat's last messages' times, after the router check
    "services/crm_nuevos_clientes.py",  # CRM conversions: joins chats only to leave familiar ones out
    "services/crm_whatsapp_conversaciones.py",  # CRM daily activity: familiar and internal chats out, ts/from_me only
    "services/whatsapp/edicion.py",  # edits: after mensaje_legible (familiar out), and the webhook ingest
    "services/whatsapp/envios.py",
    "services/whatsapp/estado.py",  # the Estado panel: familiar chats left out for everyone
    "services/whatsapp/reconcile.py",
    "services/whatsapp/webhook.py",  # the ingest
    "models/text_variable.py",  # values changed in a chat: a foreign key to the chat, reads no chat data
    "models/whatsapp_unread.py",  # unread per user: a foreign key to the chat, reads no chat data
    "services/whatsapp/auto_done.py",  # the automatic Listo: writes a mark, no user reads it
    "services/whatsapp/unread.py",  # counts only on chats its callers already found visible
    "services/whatsapp_accesos.py",
    "services/whatsapp_alta.py",  # "Crear cliente": only after the router's visible() check on the chat
    "services/whatsapp_bandeja.py",
    "services/whatsapp_lineas.py",
    "services/whatsapp_productos.py",  # only after the router's visible() check on the chat
    "services/whatsapp_vinculos.py",
}


def test_every_whatsapp_get_is_excluded_from_the_mcp():
    gets = {p for p, ops in app.openapi()["paths"].items() if "get" in ops and p.startswith("/api/whatsapp")}
    assert gets and gets <= set(tools.EXCLUDED_ROUTES), sorted(gets - set(tools.EXCLUDED_ROUTES))
    assert "/api/whatsapp" not in lectura.PENDIENTES


def test_only_the_known_modules_read_whatsapp_chats_or_messages():
    lectores = {str(p.relative_to(APP)) for p in APP.rglob("*.py") if LECTORES.search(p.read_text(encoding="utf-8"))}
    assert not any(x.startswith("mcp/") or "export" in x for x in lectores), lectores
    assert lectores == CONOCIDOS, (sorted(lectores - CONOCIDOS), sorted(CONOCIDOS - lectores))


def test_the_audit_log_gives_an_edited_messages_text_only_to_who_reads_its_line(
    mcp_client, mcp_user, rol_admin, grant_permiso, db
):
    phone = WhatsappPhone(session="Prueba", label="General", active=True)
    db.add(phone)
    db.flush()
    peer = "5491100000200"
    chat = WhatsappChat(phone_id=phone.id, chat_key=peer, jid=f"{peer}@c.us", peer_phone=peer, is_group=False)
    db.add(chat)
    db.flush()
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_MENSAJE_EDITADO, chat.id),
            usuario_id=mcp_user.id,
            tipo_accion=TipoAccion.WHATSAPP_MENSAJE_EDITADO,
            valores_anteriores={"texto": "texto viejo"},
            valores_nuevos={"texto": "texto nuevo"},
        )
    )
    db.commit()
    grant_permiso(rol_admin, "productos.ver_auditoria")
    conn = connect(mcp_client, mcp_user)

    def leer() -> str:
        result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "auditoria", "argumentos": {}})
        assert result["isError"] is False, tool_text(result)
        return tool_text(result)

    oculto = leer()
    assert "whatsapp_mensaje_editado" in oculto
    assert "texto viejo" not in oculto and "texto nuevo" not in oculto
    grant_permiso(rol_admin, "whatsapp.ver")
    visible = leer()
    assert "texto viejo" in visible and "texto nuevo" in visible
