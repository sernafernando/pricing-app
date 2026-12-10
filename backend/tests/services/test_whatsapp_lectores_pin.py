"""Every module that reads WhatsApp chats or messages is listed here (handoffs/whatsapp-familiar-plan.md §6).

A familiar chat is hidden from everyone but its line's owner by `whatsapp_accesos.visible` / `oculto_familiar`. A
new module that reads the chat tables without that filter would show it: adding one must be a deliberate choice, made
here with the read path it serves. MCP tools and exports never read them (chats are personal data).
"""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
LEE_CHATS = re.compile(r"\bWhatsappChat\b|\bWhatsappMessage\b|\bwhatsapp_chats\b|\bwhatsapp_messages\b")

# module -> why it may read the chat tables
PERMITIDOS = {
    "models/__init__.py": "model export",
    "models/whatsapp.py": "the models themselves",
    "services/anura/contacto_cliente.py": "last contact by WhatsApp: familiar chats excluded (plan #22)",
    "services/whatsapp_accesos.py": "the visibility predicate",
    "services/whatsapp_bandeja.py": "inbox reads, all through `visible` (plan #1-#12)",
    "services/whatsapp/envios.py": "send: chat checked through `visible` (plan #13)",
    "services/whatsapp/reconcile.py": "ingest (writes, no user)",
    "services/whatsapp/estado.py": "#2581 Estado panel: line activity with familiar chats left out for everyone",
    "services/whatsapp/webhook.py": "WAHA webhook ingest (#2563: writes, no user)",
    "services/whatsapp_productos.py": "#2569: products a chat mentions, only after the chat passes `visible`",
    "services/whatsapp_vinculos.py": "linker: familiar chats excluded (plan #16-#21)",
    "services/whatsapp_lineas.py": "F3 lines: marks a chat only after it passes `visible`; reads chat ids, never content",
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
