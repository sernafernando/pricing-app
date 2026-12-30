"""Every module that reads WhatsApp chats, messages or sends, or the audit table, is listed here
(handoffs/whatsapp-familiar-plan.md §6).

A familiar chat is hidden from everyone but its line's owner by `whatsapp_accesos.visible` / `oculto_familiar`. A
new module that reads the chat tables without that filter would show it: adding one must be a deliberate choice, made
here with the read path it serves. MCP tools and exports never read them (chats are personal data). A send
(`whatsapp_envios`) names its chat; an audit row of a chat action names the chat, and a send row the line and the
familiar's number: so does every reader of the audit table, unless it reads only other actions.
"""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
LEE_CHATS = re.compile(
    r"\bWhatsappChat\b|\bWhatsappMessage\b|\bWhatsappEnvio\b|\bwhatsapp_chats\b|\bwhatsapp_messages\b|\bwhatsapp_envios\b"
)
# a query over the audit model (or an alias of it), or raw SQL over its table
LEE_AUDITORIA = re.compile(
    r"(?:query|select|select_from|aliased)\([^)]*\bAuditoria\b|\b(?:FROM|JOIN|from|join)\s+auditoria\b"
)

# module -> why it may read the chat tables
PERMITIDOS = {
    "models/__init__.py": "model export",
    "models/crm_oportunidades.py": "CRM opportunities: a foreign key to the origin chat, reads no chat data",
    "routers/crm_oportunidades.py": "CRM opportunities: shows the origin chat id only when bandeja.legibles (visible) allows it",
    "models/crm_clasificacion.py": "CRM item classes: a foreign key to the chat, reads no chat data",
    "models/whatsapp.py": "the models themselves",
    "models/text_variable.py": "values changed in a chat: a foreign key to the chat, reads no chat data",
    "models/whatsapp_unread.py": "unread marks: a foreign key to the chat, reads no chat data",
    "models/whatsapp_carpetas.py": "folders and flags: a foreign key to the chat, reads no chat data",
    "routers/whatsapp_bandeja.py": "the inbox's cierre: reads the chat only after chat_legible (familiar out)",
    "services/crm_clasificaciones.py": "the shared cierre mark: the chat's last message times, after that check",
    "services/crm_nuevos_clientes.py": "CRM conversions: joins chats only to leave familiar ones out",
    "services/crm_whatsapp_conversaciones.py": "CRM daily activity: familiar and internal chats excluded, reads only ts/from_me",
    "services/anura/contacto_cliente.py": "last contact by WhatsApp: familiar chats excluded (plan #22)",
    "services/whatsapp_accesos.py": "the visibility predicate",
    "services/whatsapp_alta.py": "create the customer of a chat: its messages only after the inbox's `chat` (visible); "
    "links through whatsapp_vinculos (familiar refused)",
    "services/whatsapp_bandeja.py": "inbox reads, all through `visible` (plan #1-#12)",
    "services/whatsapp/auto_done.py": "the automatic Listo: writes a mark, no user reads it; familiar chats never take one",
    "services/whatsapp/derivar.py": "hand-off (W4): chat checked through `visible`, a familiar chat is a 409 es_familiar",
    "services/whatsapp/edicion.py": "edit of a sent text: message checked through `visible`; and the webhook ingest",
    "services/whatsapp/envios.py": "send: chat checked through `visible` (plan #13)",
    "services/whatsapp/reconcile.py": "ingest (writes, no user)",
    "services/whatsapp/estado.py": "line status panel: a line's newest message leaves out every familiar chat",
    "services/whatsapp/unread.py": "unread per user: only over chats the caller already took through `visible`",
    "services/whatsapp/webhook.py": "WAHA webhook ingest (#2563: writes, no user)",
    "services/whatsapp_productos.py": "#2569: products a chat mentions, only after the chat passes `visible`",
    "services/whatsapp_vinculos.py": "linker: familiar chats excluded (plan #16-#21)",
    "scripts/reparar_clientes_faltantes.py": "maintenance script, no user: its undo keeps a customer that has a chat; "
    "reads only whether one exists, shows a total",
    "services/whatsapp_lineas.py": "F3 lines: marks a chat only after it passes `visible`; reads chat ids, never content",
}
# module -> why its audit reads never return a familiar chat's row
AUDITORIA_PERMITIDOS = {
    "api/endpoints/auditoria.py": "general list: `auditoria_oculta` hides them; a product's history: `es_de_producto`",
    "api/endpoints/productos_export.py": "product filters: `es_de_producto` only",
    "api/endpoints/productos_listing.py": "product filters: `es_de_producto` only",
    "api/endpoints/productos_stats.py": "product filters: `es_de_producto` only",
    "scripts/backfill_auditoria_entidad.py": "maintenance script, no user: moves ids into the entity columns",
    "scripts/fresh_start_sell_out.py": "maintenance script, no user: counts and deletes its own sell-out actions",
    "services/ml_ads/contributions.py": "ad contribution actions only",
    "services/ml_publications/view/filters.py": "product filter: es_de_producto only",
    "services/ml_publications/view/origin.py": "PxQ price and ML link actions only",
    "services/producto_specs/fijar.py": "who fixed a product's specs: entidad_tipo `specs_producto` rows only",
    "services/producto_specs/seguir.py": "a base notebook's history: entidad_tipo `specs_base` rows only, which only the "
    "two specs actions write",
    "services/tienda_filtros.py": "product filters: `es_de_producto` only",
    "services/tn_vinculaciones/consultas.py": "a TN variant link history: entidad_tipo `tn_vinculo` rows only",
    "services/whatsapp/auto_done.py": "whether a person undid a chat's mark, never shown; after `oculto_familiar`",
    "services/whatsapp_vinculos.py": "a chat's last link row, read for a chat already through `oculto_familiar`",
}
# Readers in open PRs, allowed before they land: remove from here once on main (they then sit in PERMITIDOS).
EN_CAMINO: dict[str, str] = {}


def _lectores() -> set[str]:
    return {str(f.relative_to(APP)) for f in APP.rglob("*.py") if LEE_CHATS.search(f.read_text(encoding="utf-8"))}


def test_only_the_listed_modules_read_whatsapp_chats():
    lectores = _lectores()
    assert lectores - set(PERMITIDOS) - set(EN_CAMINO) == set(), "new reader: filter familiar chats, then list it"
    assert set(PERMITIDOS) - lectores == set(), "listed module no longer reads them: remove it"
    assert not set(EN_CAMINO) & set(PERMITIDOS), "landed: keep it only in PERMITIDOS"


def test_no_mcp_tool_or_export_reads_whatsapp_chats():
    assert not [m for m in _lectores() if m.startswith("mcp/") or "export" in m]


def test_only_the_listed_modules_read_the_audit_table():
    lectores = {
        str(f.relative_to(APP)) for f in APP.rglob("*.py") if LEE_AUDITORIA.search(f.read_text(encoding="utf-8"))
    }
    assert lectores - set(AUDITORIA_PERMITIDOS) == set(), "new audit reader: hide familiar chats' rows, then list it"
    assert set(AUDITORIA_PERMITIDOS) - lectores == set(), "listed module no longer reads it: remove it"
