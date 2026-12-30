"""Read tools of the MCP server: one tool per backing GET endpoint, with full parity (L6).

Single source of truth: each tool's input schema is DERIVED from its endpoint's OpenAPI parameters (names,
types, enums, patterns, defaults, descriptions). A new filter on the endpoint is a new tool argument with no
change here; `tests/mcp/test_mcp_parity.py` fails when an endpoint under the parity prefixes is neither a tool
nor excluded with a reason, or when a tool hides a parameter or response field.

The tool returns the endpoint's JSON as is, with three documented exceptions: paging is capped (MAX_PAGE),
product costs are dropped without `productos.ver_costos` (L3 Q4) on the product tools, and oversized results
are cut with `truncated: true` plus how to fetch the rest.
"""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote, unquote

from jsonschema import Draft202012Validator

from app.mcp import loopback

MAX_PAGE = 50
DEFAULT_PAGE = 20
MAX_RESULT_BYTES = 200_000
MAX_STRING_CHARS = 4_000

# Every GET route under these prefixes must be a tool or be excluded below (parity test).
PARITY_PREFIXES = ("/api/ml-publications", "/api/ml-metricas", "/api/promociones")

# WhatsApp chats are personal data, and a familiar chat is seen only by its line's owner
# (handoffs/whatsapp-familiar-plan.md #27): no MCP read, generic or curated.
WHATSAPP_PERSONAL = "WhatsApp chats and numbers: personal data, familiar chats only for the line's owner"

SESION = "the web session itself (who is signed in and what the web app may show); the MCP has its own"
MCP_ADMIN = "administration of the MCP itself (connections, write grants); never through an assistant"
USUARIOS_ADMIN = "user, role and permission administration; never through an assistant"
CONFIG_KV = "admins' free key/value settings store: nothing keeps credentials out of it"
ACTIVIDAD_STAFF = "which staff member did what and when (staff activity audit, not business data)"
VENTA_EN_PRUEBAS = "sale entry still in tests (Odoo in homologation, admins only); it carries customers' documents"
CHAT_INTERNO = "what the staff write to each other on a sale still in tests, and its files"
SERIALS_OFF = (
    "loading serials in the depot and ticking them on a sale, turned off and admins only until the stock leaves GBP"
)
ARCHIVO_ZPL = "label file (ZPL) for the printer, not data"
IMAGEN_NOTEBOOK = "image file (photo, drawn image or zip), not data; what is ready is read through producto_imagenes"
NEW_PURCHASES_OFF = "the purchases made in Pricing are only test ones until the migration (odoo-roadmap N)"

EXCLUDED_ROUTES: dict[str, str] = {
    "/api/administracion/compras-nuevas/pedidos": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/opciones": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/productos": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/{order_id}": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/{order_id}/recepcion": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/responsables": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/papelera": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/papelera/{trash_id}": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/{order_id}/adjuntos": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/adjuntos/{attachment_id}/descargar": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/pedidos/{order_id}/odoo": NEW_PURCHASES_OFF,
    "/api/administracion/compras-nuevas/fuentes-de-fondos": NEW_PURCHASES_OFF,
    "/api/serial-units/purchases": SERIALS_OFF,
    "/api/serial-units/products": SERIALS_OFF,
    "/api/serial-units/file-example": SERIALS_OFF,
    "/api/serial-units/purchases/{pedido_id}": SERIALS_OFF,
    "/api/sale-units": SERIALS_OFF,
    "/api/sale-units/{sale_id}": SERIALS_OFF,
    "/api/ventas-fuera-pedidos": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/{pedido_id}": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/{pedido_id}/documentos": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/{pedido_id}/envios": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/{pedido_id}/envios/precio": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/{pedido_id}/documentos/{documento_id}/pdf": VENTA_EN_PRUEBAS,
    "/api/document-messages/{document_kind}/{document_id}": CHAT_INTERNO,
    "/api/document-messages/{document_kind}/{document_id}/people": CHAT_INTERNO,
    "/api/document-messages/attachments/{attachment_id}": CHAT_INTERNO,
    "/api/ventas-fuera-pedidos/opciones": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/clientes": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/clientes/{cust_id}": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/odoo": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/productos": VENTA_EN_PRUEBAS,
    "/api/ventas-fuera-pedidos/productos/elegidos": VENTA_EN_PRUEBAS,
    "/api/producto-imagenes/{item_id}/foto": IMAGEN_NOTEBOOK,
    "/api/producto-imagenes/{item_id}/zip": IMAGEN_NOTEBOOK,
    "/api/producto-imagenes/{item_id}/{variante_id}": IMAGEN_NOTEBOOK,
    "/api/ventas-ml/exportar-operaciones": "file export (xlsx); the same rows are read through ventas_ml_detalladas",
    "/api/ml-ventas-ops/sales/export": "file export (xlsx); the same rows are read through the curated ventas_ml tool",
    "/api/nubimetrics/mercado": (
        "live call to Nubimetrics that spends the company's request budget; reached only through the curated, "
        "capped mercado_* tools (app/mcp/mercado.py, owner L5)"
    ),
    "/api/mercadopago/transferencias": (
        "names and bank accounts of third parties; read only through the curated mercadopago_transferencias tool, "
        "which also asks for the missing report"
    ),
    "/api/nubimetrics/estado": "admin settings of the Nubimetrics integration (nubimetrics.config)",
    "/api/nubimetrics/categorias": (
        "live call to Nubimetrics that spends the company's request budget; reached only through curated, capped "
        "tools (plan PR-MCP ranking_categoria, not built yet)"
    ),
    "/api/nubimetrics/categorias/{categoria}/ranking": (
        "live call to Nubimetrics that spends the company's request budget; reached only through curated, capped "
        "tools (plan PR-MCP ranking_categoria, not built yet)"
    ),
    "/api/menu-personal": "the caller's own sidebar layout (hidden entries, home page): a UI preference, no business data",
    "/api/crm/llamadas/quienes": "SPA filter helper: the person / line option list of the call log",
    "/api/crm/llamadas/clientes": "SPA customer picker to link a number; clientes searches customers",
    "/api/crm/llamadas/exportar": "xlsx file; same rows as crm_llamadas",
    "/api/crm/llamadas/{anura_id}/grabacion": (
        "audio stream of a call recording for a person to listen to (clientes.escuchar_llamadas, every play audited); "
        "the call's data, recorded or not, is crm_llamadas"
    ),
    "/api/crm/clientes": "the opportunity form's customer picker (code, name, city); the customer data has its own tools",
    "/api/crm/vendedores": "the opportunity form's seller picker (user id and name); crm_oportunidades already names sellers",
    "/api/odoo/calendario/eventos": "acts in Odoo with the user's own key; the MCP stays out of personal calendars",
    "/api/odoo/calendario/cumpleanos": "birthday details are outside the login-only badge exception",
    "/api/odoo/calendario/resumen": "the top bar's calendar icon, read with the user's own key; the MCP stays out of "
    "personal calendars",
    "/api/odoo/calendario/eventos/{evento_id}": (
        "acts in Odoo with the user's own key; the MCP stays out of personal calendars"
    ),
    "/api/odoo/calendario/personas": (
        "who the calendar pickers may invite (people with an Odoo twin): calendar UI only; the MCP stays out of Odoo"
    ),
    "/api/rrhh/cuenta-corriente/{empleado_id}": "GET with a side effect: creates the account and commits (rrhh_cuenta_corriente.py:251)",
    "/api/rrhh/hikvision/usuarios": "live call to the Hikvision device (ISAPI)",
    "/api/rrhh/empleados/exportar-excel": "file download",
    "/api/rrhh/documentos/{documento_id}/descargar": "file download",
    "/api/rrhh/art/{caso_id}/documentos/{doc_id}/download": "file download",
    "/api/rrhh/horas-extras/exportar": "file download",
    "/api/rrhh/reportes/exportar/{tipo}": "file download",
    "/api/rrhh/horas-extras/config": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/rrhh/reportes/presentismo-diario": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/rrhh/ubicaciones-oficina": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/odoo/tareas/proyectos": "acts in Odoo with the user's own key; the MCP stays out of personal task boards",
    "/api/odoo/tareas/proyectos/{proyecto_id}/tablero": (
        "acts in Odoo with the user's own key; the MCP stays out of personal task boards"
    ),
    "/api/odoo/tareas/mias": "acts in Odoo with the user's own key; the MCP stays out of personal task boards",
    "/api/odoo/tareas/proyectos/{proyecto_id}": (
        "acts in Odoo with the user's own key; the MCP stays out of personal task boards"
    ),
    "/api/odoo/tareas/{tarea_id}": "acts in Odoo with the user's own key; the MCP stays out of personal task boards",
    "/api/ventas-fuera-pdf/operaciones/listado": "same PDF operations as the curated ventas_por_fuera tool (curated tool wins)",
    "/api/ventas-fuera-pdf/cargas/{carga_id}/control": "one upload's PDF-vs-GBP control report (uploads screen, incident"
    " 11/12); an operator check, not a sales read",
    "/api/tienda-nube-reconcile/excepciones": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/tn-measurement-profiles/suggestion": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/tickets/tickets/{ticket_id}/adjuntos/{adjunto_id}/descargar": "file download",
    "/api/tickets/tickets/vikunja/estado": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/tickets/sectores/{sector_id}": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/tickets/workflows/{workflow_id}": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/turbo/asignaciones/resumen": "courier names per assignment (staff personal data), same as turbo/motoqueros",
    "/api/preparacion/etiquetas-ml/impresiones": (
        "Etiquetas ML print log: which staff member printed what and when (staff activity audit, not business data)"
    ),
    "/api/preparacion/etiquetas-ml/impresiones/{impresion_id}": "one entry of the Etiquetas ML print log (staff audit)",
    "/api/etiquetas-envio/pdf/{pdf_id}/archivo": "a binary PDF of shipping labels (a file to print, not data)",
    "/api/tienda-nube-reconcile/reporte": (
        "runs a live GBP SOAP export (report 78, up to 60s) on every call (inventario §3.1 rule 3)"
    ),
    "/api/pxq/{item_id}/live": "live call to the ml-webhook proxy on every request (inventario §3.1 rule 3)",
    "/api/tn-vinculaciones/{tn_variant_id}/tn-en-vivo": (
        "live Tienda Nube call that spends the store's API budget; not for assistants"
    ),
    "/api/extension/ml-sidepanel/descargar": "zip file of the Chrome extension, not data",
    "/api/productos/tienda/find": "row positions for the screen's in-table find (UI navigation); same rows as the Tienda list",
    "/api/extension/ml-sidepanel/version": "extension update check (manifest version), not data",
    "/api/asignaciones/mis-asignaciones": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/gestion-full/envios/{inbound_id}/export/ops": "file export",
    # Slice D (RMA, claims, seriales, ml-ads, ml-bot). These GETs call MercadoLibre through the ml-webhook proxy and
    # write the answer back (rma_claims_ml, RmaClaimMLMessage) inside the GET: live calls stay out (inventario §3.1
    # rule 3), like /api/pxq/{item_id}/live.
    "/api/claims-dashboard/{claim_id}": (
        "live call to the ml-webhook proxy that also writes rma_claims_ml when the claim is not cached (§3.1 rule 3)"
    ),
    "/api/clientes/alta/padron": (
        "live call to ARCA's Padrón A13 (WSAA login + SOAP) to prefill a new customer's identity (§3.1 rule 3)"
    ),
    "/api/seriales/traza/{serial}": (
        "live call to the ml-webhook proxy for the claims, which also writes rma_claims_ml (§3.1 rule 3)"
    ),
    "/api/seriales/traza/ml/{ml_id}": (
        "live call to the ml-webhook proxy and the GBP parser, which also writes rma_claims_ml (§3.1 rule 3)"
    ),
    "/api/seriales/claims/{claim_id}/messages": (
        "live call to the ml-webhook proxy when the cache is empty, which also writes the messages (§3.1 rule 3)"
    ),
    "/api/seriales/orders/{order_id}/messages": "live call to MercadoLibre through the ml-webhook proxy (§3.1 rule 3)",
    "/api/seriales/ml-attachment": "image file proxied live from MercadoLibre (signed link), not data",
    "/api/seriales/ml-claim-attachment": "claim attachment file proxied live from MercadoLibre (signed link), not data",
    "/api/ml-bot/config": (
        "the bot's free key/value settings store (prompt, rosters): nothing keeps credentials or staff data out of it"
    ),
    "/api/gestion-full/package/export/ml": "file export",
    "/api/gestion-full/package/export/ops": "file export",
    "/api/pedidos-export/estadisticas-sincronizacion": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/pedidos-export/estadisticas/{export_id}": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/pedidos-export/por-export/{export_id}": "no screen reads it (screen parity: the MCP reads what the app shows); customer data",
    "/api/pedidos-export/todos": "no screen reads it (screen parity: the MCP reads what the app shows); customer data",
    "/api/pedidos-export/{soh_id}/items": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/pedidos-export-v2": "no screen reads it (screen parity: the MCP reads what the app shows); customer data",
    "/api/pedidos-export-v2/estadisticas": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/pedidos-preparacion/estadisticas": "its tab needs ordenes.ver_preparacion AND produccion.ver_preparacion; the allowlist checks any-of",
    "/api/sale-order-status": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/sale-order-status/by-category/{category}": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/turbo/motoqueros": "courier names and phones (staff personal data); owner to decide",
    "/api/rentabilidad": "no screen reads it any more (TabRentabilidad was removed; Métricas ML is the curated metricas_* tools)",
    "/api/rentabilidad/filtros": "no screen reads it any more (TabRentabilidad was removed; Métricas ML is the curated metricas_* tools)",
    "/api/rentabilidad/buscar-productos": "no screen reads it any more (TabRentabilidad was removed; Métricas ML is the curated metricas_* tools)",
    "/api/calculos/exportar/excel": "xlsx file; same rows as productos_calculos",
    "/api/precios/alcance": (
        "what saving a price over the Costo TP would move: only the notice the panel shows before that save, "
        "which the MCP does not offer"
    ),
    "/api/precios/historial/{item_id}": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/precios/variantes-envio": "no screen reads it (screen parity: the MCP reads what the app shows)",
    "/api/exportar-clasica": "file export (ExportModal); same data as the productos query",
    "/api/exportar-lista-gremio": "file export (ExportModal); same data as the productos query",
    "/api/exportar-lista-sugerido": "file export (ExportModal); same data as the productos query",
    "/api/exportar-lista-web-transferencia": "file export (ExportModal); same data as the productos query",
    "/api/exportar-vista-actual": "file export (ExportModal); same data as the productos query",
    "/api/exportar-web-transferencia": "file export (ExportModal); same data as the productos query",
    "/api/producto-categorias/{categoria_id}/sugerencia-tn": "calls the external embedder service on each request",
    "/api/producto-categorias/subcategorias/{subcategoria_id}/sugerencia-tn": "calls the external embedder service on each request",
    "/api/pxq/{item_id}/markup": "may call the ml-webhook proxy and store a shipping refresh (not read-only)",
    "/api/administracion/compras/adjuntos/{adjunto_id}/descargar": (
        "file download of an attachment; its metadata is read with the adjuntos lists of pricing_consultar"
    ),
    "/api/administracion/compras/oc-match/jobs/{job_id}/excel": "xlsx file; same rows as compras_oc_match_job",
    "/api/administracion/compras/health": "unauthenticated health check, no data",
    "/api/ml-publications/view/items/export": "xlsx file; same rows as pubml_items",
    "/api/ml-publications/view/products/export": "xlsx file; same rows as pubml_products",
    "/api/ml-publications/view/items/find": "row positions for the screen's in-table find (UI navigation); same rows as pubml_items",
    "/api/ml-publications/view/products/find": (
        "row positions for the screen's in-table find (UI navigation); same rows as pubml_products"
    ),
    "/api/ml-publications/view/stock-audit/export": "xlsx file; same rows as pubml_stock_audit",
    "/api/ml-publications/view/stock-audit/facets": (
        "SPA filter helper: the Marca / Subcategoría option lists of the audit's product filter"
    ),
    "/api/ml-metricas/board/export": "xlsx file; same rows as metricas_board",
    "/api/ml-metricas/board/find": "row positions for the screen's in-table find (UI navigation); same rows as metricas_board",
    "/api/ml-metricas/board/clientes/llamadas/{anura_id}/grabacion": (
        "audio stream of a call recording for a person to listen to (clientes.escuchar_llamadas, every play "
        "audited); the call's data, recorded or not, is metricas_board_cliente_llamadas"
    ),
    "/api/ml-publications/view/product-ids": "SPA bulk-selection helper: ids only",
    "/api/ml-publications/view/facets": "SPA split of pubml_items: the same chip counts as /view/items?facets=true",
    "/api/ml-publications/view/status-item-ids": "SPA bulk-selection helper: ids only",
    "/api/ml-publications/view/hay-mejores-exclusion-item-ids": "SPA bulk-selection helper: ids only",
    "/api/ml-publications/view/hay-mejores-criterios-item-ids": "SPA bulk-selection helper: ids only",
    "/api/ml-publications/layouts/{vista}": "per-user UI layout/preset preferences, not pricing data",
    "/api/ml-publications/presets": "per-user UI layout/preset preferences, not pricing data",
    "/api/whatsapp/lineas": WHATSAPP_PERSONAL,
    "/api/whatsapp/lineas/duenios-posibles": WHATSAPP_PERSONAL,
    "/api/whatsapp/lineas/{phone_id}/familiares": WHATSAPP_PERSONAL,
    "/api/whatsapp/vinculacion": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/text-values": WHATSAPP_PERSONAL,
    "/api/whatsapp/quick-replies": "WhatsApp: the reply box's saved texts, picked on the screen; the MCP does not reply",
    "/api/text-variables": "The user's variables for the texts written on the screen; the MCP writes its own",
    "/api/text-variables/recipients": "The picker of who a variable is shared with, a write the MCP does not do",
    "/api/whatsapp/unread-chats": WHATSAPP_PERSONAL,
    # The day's items name each WhatsApp chat's contact; the MCP reads the day's counters (crm_actividad) instead.
    "/api/crm/actividad/{fecha}/items": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/derivar/vista-previa": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/mensajes": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/contactos": WHATSAPP_PERSONAL,
    "/api/whatsapp/mensajes/{mensaje_id}/media": WHATSAPP_PERSONAL,
    "/api/whatsapp/accesos": WHATSAPP_PERSONAL,
    "/api/whatsapp/accesos/opciones": WHATSAPP_PERSONAL,
    "/api/whatsapp/numeros": WHATSAPP_PERSONAL,
    "/api/whatsapp/clientes": WHATSAPP_PERSONAL,
    "/api/whatsapp/numeros-para-vincular": WHATSAPP_PERSONAL,
    "/api/whatsapp/internos": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/productos": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/alta": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/suggested-customers": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/history": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/history/{source}": WHATSAPP_PERSONAL,
    "/api/whatsapp/estado": WHATSAPP_PERSONAL,
    # a user's own folders and flags of his chats (carpetas PR 1)
    "/api/whatsapp/carpetas": WHATSAPP_PERSONAL,
    "/api/whatsapp/etiquetas": WHATSAPP_PERSONAL,
    "/api/whatsapp/chats/{chat_id}/organizacion": WHATSAPP_PERSONAL,
    # Company mail (mail-imap E7): reads go through lectura's crm_mail_* entries; these are not for an assistant.
    "/api/mail/buzones": "Mail: the owner's mailbox ABM (servers, users, assignments); never through an assistant",
    "/api/gbp/ws-vendedores": "GBP: each seller's web-service login (admin only); never through an assistant",
    "/api/mail/mensajes/{mensaje_id}/adjuntos/{indice}": "Mail: an attachment's raw bytes, a file download",
    "/api/mail/vincular/clientes": "Mail: the picker of the manual link, a write the MCP does not do",
    "/api/mail/vincular/proveedores": "Mail: the picker of the manual link, a write the MCP does not do",
    "/api/mail/buzones/{buzon_id}/carpetas": "Mail: the server folders to pick for a bulk move, a write the MCP does not do",
    "/api/mail/dominios": "Mail: the owner's ABM of each domain's servers; never through an assistant",
    "/api/mail/firmas": "Mail: the admin list of everyone's signatures (mail.administrar); never through an assistant",
    "/api/mail/firmas/mia": "Mail: my signature, edited on its own screen; the MCP neither edits nor sends with signatures",
    "/api/mail/firmas/opciones": "Mail: the composer's signature choices for a mailbox; the MCP does not use signatures",
    "/api/mail/firmas/usuarios/{usuario_id}": "Mail: an admin editing a user's signature; never through an assistant",
    "/api/mail/firmas/buzones/{buzon_id}": "Mail: an admin editing a mailbox's signature; never through an assistant",
    "/api/mail/sugerencias": "Mail: the composer's address autocomplete while typing; the data has its own entries",
    "/api/mail/templates": "Mail: the composer's templates, picked on the screen; the MCP writes its own drafts",
    "/api/mail/text-values": "Mail: what the variables put in a mail to an address, while writing it on the screen",
    "/api/mail/templates/recipients": "Mail: the picker of who a template is shared with, a write the MCP does not do",
    "/api/mail/carpetas": "Mail: the inbox's folder tree with unread counts; crm_mail_* entries already read the mail",
    "/api/mail/seleccion": "Mail: the ids to select for a bulk action in the inbox; crm_mail_* entries already read the mail",
    "/api/mail/seleccion-conversaciones": "Mail: the ids to select for a bulk action in the inbox, by conversation",
    "/api/mail/conversaciones": "Mail: the inbox grouped by conversation; crm_mail_mensajes already lists the same mail",
    "/api/mail/mensajes/{mensaje_id}/conversacion": "Mail: the tree of the grouped inbox; crm_mail_mensaje brings the thread",
    "/api/mail/posicion": "Mail: a mail's place in the inbox list; screen only",
    "/api/mail/preferencias": "Mail: the user's own inbox switch; screen only",
    # The rest of the app (owner 2026-12-15, "acceso a todo"): kept off on purpose (session, transport, user admin).
    "/api/auth/me": SESION,
    "/api/oauth/requests/{req}": "the OAuth consent request of a connecting client; the MCP's own sign-in",
    "/api/mcp/connections": MCP_ADMIN,
    "/api/admin/mcp/acciones": MCP_ADMIN,
    "/api/admin/mcp/connections": MCP_ADMIN,
    "/api/admin/mcp/escritura": MCP_ADMIN,
    "/api/sse/stream": "server-sent event stream of the web app; not a read",
    "/api/sounds": "the web app's notification sounds (audio files)",
    "/api/weather/current": "live call to the weather service for the top bar",
    "/api/gbp-parser": "live GBP parser call (ERP SOAP)",
    "/api/gbp-parser/health": "live GBP parser health check, no data",
    "/api/integraciones/ml-publicar/padron": (
        "ML-Publicar Coolify service sync of the tb_item mirror; no UI screen "
        "(screen parity: the MCP reads what the app shows)"
    ),
    "/api/admin/configuracion": CONFIG_KV,
    "/api/admin/configuracion/{clave}": CONFIG_KV,
    # clasica-auto-delete: the rule's settings screens (admin menu, per-product modal) and its deletion log with
    # Restaurar; not offered to the MCP until the owner asks for it.
    "/api/clasica-auto-delete/settings": "admin setting of the automatic Clásica price deletion (admin menu)",
    "/api/clasica-auto-delete/products/{item_id}": "per-product setting of the automatic Clásica price deletion",
    "/api/clasica-auto-delete/deletions": "deletion log of the automatic Clásica price deletion (Restaurar screen)",
    "/api/permisos/catalogo": USUARIOS_ADMIN,
    "/api/permisos/mis-permisos": SESION,
    "/api/permisos/roles/{rol_codigo}/permisos": USUARIOS_ADMIN,
    "/api/permisos/usuario/{usuario_id}": USUARIOS_ADMIN,
    "/api/permisos/usuario/{usuario_id}/overrides": USUARIOS_ADMIN,
    "/api/permisos/verificar/{permiso_codigo}": SESION,
    "/api/roles": USUARIOS_ADMIN,
    "/api/roles/{rol_id}": USUARIOS_ADMIN,
    "/api/roles/{rol_id}/permisos": USUARIOS_ADMIN,
    "/api/roles/{rol_id}/usuarios": USUARIOS_ADMIN,
    "/api/usuarios": USUARIOS_ADMIN,
    "/api/usuarios/vendedores": USUARIOS_ADMIN,
    "/api/usuarios/{usuario_id}/roles-adicionales": USUARIOS_ADMIN,
    # Logística: the listings with recipients are read (slice C2, owner opt-in); this one calls Tienda Nube live.
    "/api/pedidos-local": "live Tienda Nube call for orders missing locally",
    "/api/etiquetas-envio/estadisticas": "no screen reads it, and it carries shipping cost only the UI hides (envios_flex.config)",
    "/api/etiquetas-envio/export": "file export (xlsx) of the Envíos Flex listing",
    "/api/etiquetas-envio/{shipping_id}/etiqueta": ARCHIVO_ZPL,
    "/api/etiquetas-colecta/{shipping_id}/etiqueta": ARCHIVO_ZPL,
    "/api/etiquetas-envio/{shipping_id}/etiqueta-manual": ARCHIVO_ZPL,
    "/api/pedidos-simple/{soh_id}/etiqueta-zpl": ARCHIVO_ZPL,
    "/api/turbo/envios/{shipping_id}/detalle": "live MercadoLibre call that also writes the shipment status",
    "/api/etiquetas-envio/operaciones-masivas-logistica": ACTIVIDAD_STAFF,
    "/api/etiquetas-envio/{shipping_id}/logistica/historial": ACTIVIDAD_STAFF,
    "/api/etiquetas-envio/pistoleado/stats": ACTIVIDAD_STAFF + " (scans per operator)",
    # Slice C: files.
    "/api/cuentas-corrientes/exportar": "file export (xlsx) of the current accounts; the rows are read through "
    "cuentas_corrientes_clientes and cuentas_corrientes_proveedores",
    "/api/administracion-caja/archivos/{archivo_id}": "file download (an attached document), not data",
}

SECRET_ARGUMENTS = frozenset({"confirm_token"})

_COST_KEY = re.compile(r"(^|_)costos?(_|$)")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    path: str
    title: str
    description: str
    strip_costs: bool = False
    # Extra endpoints merged into the answer: {result key: path}; each gets the arguments it accepts.
    companions: dict[str, str] = field(default_factory=dict)
    main_key: str | None = None
    # Required dates the tool fills with the last 30 days when omitted: (from param, to param).
    default_period: tuple[str, str] | None = None
    # Composite tools: arguments on top of `path`'s and the coroutine that answers instead of a plain GET.
    extra_properties: dict[str, Any] = field(default_factory=dict)
    runner: Callable[[BuiltTool, dict[str, Any], str], Awaitable[Any]] | None = None
    # Endpoint parameters the tool does not offer (e.g. a refresh that would spend a paid quota).
    omit: tuple[str, ...] = ()
    # Response keys dropped at any depth before the answer reaches the client (e.g. a WhatsApp chat id).
    drop_keys: tuple[str, ...] = ()
    # For an endpoint with no limit/page_size: the MCP pages the answer itself (limit <= MAX_PAGE, offset). The
    # value names the rows: "" a top-level list, "group.rows" the rows nested in a list of groups.
    slice_rows: str | None = None


CATALOG: tuple[ToolSpec, ...] = (
    # Publicaciones ML: views, facets, KPIs
    ToolSpec(
        "pubml_items",
        "/api/ml-publications/view/items",
        "Publicaciones ML: publicaciones",
        "Publicaciones ML, vistas Publicaciones y Precios: one row per publication with every filter, sort and "
        "column of the screen (pms = product manager user ids, see `pms`).",
    ),
    ToolSpec(
        "pubml_products",
        "/api/ml-publications/view/products",
        "Publicaciones ML: productos",
        "Publicaciones ML, vista Producto: one row per active product, the ones without publications included "
        "(publications_count 0; con_mla=true leaves them out). A filter about publications lists only the ones that "
        "have them.",
    ),
    ToolSpec(
        "pubml_groups",
        "/api/ml-publications/view/groups",
        "Publicaciones ML: agrupado",
        "Publicaciones ML, vista Agrupado: rows grouped by a dimension.",
    ),
    ToolSpec(
        "pubml_stats",
        "/api/ml-publications/view/stats",
        "Publicaciones ML: conteos",
        "Facet counts of the Publicaciones ML filters for the current filter set. tarjetas_sin_mla=true counts as "
        "the Producto view does: its products without publications too.",
    ),
    ToolSpec(
        "pubml_kpis",
        "/api/ml-publications/view/kpis",
        "Publicaciones ML: KPIs",
        "KPI strip of Publicaciones ML for the current filter set.",
    ),
    ToolSpec(
        "pubml_stock_audit",
        "/api/ml-publications/view/stock-audit",
        "Auditoría de stock",
        "Reportes › Auditoría de stock (Valor stock and the audit table): stock ERP and Full valued in USD and ARS, rows and "
        "KPIs; rows per brand, category or product (`nivel`, drill with `grupo_marca` / `grupo_categoria`), sales, "
        "coverage and rotation split into ERP and Full. `canal` (ml, fuera, todo) changes only the sales columns; "
        "`ocultar_sin_stock` drops the rows whose ERP + Full stock is 0.",
    ),
    ToolSpec(
        "pubml_rotacion",
        "/api/ml-publications/view/rotacion",
        "Rotación de productos",
        "The Auditoría de stock's rotation figures of the products in `item_ids` (comma-separated, up to 500): "
        "Días de cobertura, Rotación (veces) and Stock promedio of the whole product (ERP + Full stock, ML sales "
        "of the last 30 days up to today). Needs ml_metricas.ver.",
    ),
    ToolSpec(
        "pubml_mejores_ofertas_count",
        "/api/ml-publications/view/mejores-ofertas/count",
        "Hay mejores ofertas: total",
        "How many publications have better promotions available.",
    ),
    ToolSpec(
        "pubml_mejores_ofertas_por_pm",
        "/api/ml-publications/view/mejores-ofertas/por-pm",
        "Hay mejores ofertas por PM",
        "Publications with better promotions available, per product manager.",
    ),
    # Publication panel tabs
    ToolSpec(
        "pubml_item",
        "/api/ml-publications/view/items/{item_id}",
        "Publicación: resumen",
        "Publication panel (Resumen, Datos, Full, Precios): every stored field, stock per location, Full.",
    ),
    ToolSpec(
        "pubml_item_variations",
        "/api/ml-publications/view/items/{item_id}/variations",
        "Publicación: variantes",
        "Variations of a publication.",
    ),
    ToolSpec(
        "pubml_item_events",
        "/api/ml-publications/view/items/{item_id}/events",
        "Publicación: eventos",
        "Publication panel, tab Eventos.",
    ),
    ToolSpec(
        "pubml_item_history",
        "/api/ml-publications/view/items/{item_id}/history",
        "Publicación: historial",
        "Publication panel, tab Historial.",
    ),
    ToolSpec(
        "pubml_product_envio",
        "/api/ml-publications/view/products/{item_id}/envio",
        "Producto: envío",
        "Shipping data of a product's publications.",
    ),
    ToolSpec(
        "pubml_item_product_links",
        "/api/ml-publications/items/{item_id}/product-links",
        "Publicación: producto vinculado",
        "Publication panel, tab Producto: the ERP product links.",
    ),
    ToolSpec(
        "pubml_product_links",
        "/api/ml-publications/product-links",
        "Vínculos publicación-producto",
        "Publication to ERP product links.",
    ),
    ToolSpec(
        "pubml_product_links_coverage",
        "/api/ml-publications/product-links/coverage",
        "Cobertura de vínculos",
        "Coverage of publication to product links.",
    ),
    ToolSpec(
        "pubml_status",
        "/api/ml-publications/status",
        "Estado de la sincronización",
        "Freshness of the Publicaciones ML data.",
    ),
    ToolSpec(
        "pubml_settings",
        "/api/ml-publications/settings",
        "Configuración de Publicaciones ML",
        "Settings of Publicaciones ML.",
    ),
    # Promos and competition tabs
    ToolSpec("promos_list", "/api/promociones", "Promociones", "Seller promotions."),
    ToolSpec(
        "promos_promotion_items",
        "/api/promociones/{promotion_id}/items",
        "Promoción: publicaciones",
        "Publications of one promotion.",
    ),
    ToolSpec(
        "promos_item",
        "/api/promociones/item/{mla_id}",
        "Publicación: promos",
        "Publication panel, tab Promos: applied and candidate promotions with prices, nuestro_markup and "
        "markup_sell_in_out. `promotion_types` / `promotion_names` apply the tab's filter.",
        extra_properties={
            "promotion_types": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 20,
                "description": "Promociones tab filter: keep only these promotion types (e.g. SMART, DEAL).",
            },
            "promotion_names": {
                "type": "object",
                "additionalProperties": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
                "maxProperties": 20,
                "description": "Promociones tab filter: per promotion type, keep only these promotion names.",
            },
        },
        runner=lambda tool, args, username: _promos_item_filtered(tool, args, username),
    ),
    ToolSpec(
        "promos_item_markup",
        "/api/promociones/item/{mla_id}/markup",
        "Publicación: markup a un precio",
        "Markup (with sell out, c/ SO) of a publication at a given price.",
    ),
    ToolSpec(
        "promos_item_confirmacion_ml",
        "/api/promociones/item/{mla_id}/confirmacion-ml",
        "Publicación: confirmación de ML",
        "What Mercado Libre reports for the publication's promotions.",
    ),
    ToolSpec(
        "promos_item_hay_mejores_criterios",
        "/api/promociones/item/{mla_id}/hay-mejores-criterios",
        "Publicación: criterios hay mejores",
        "Per-publication application criteria for hay_mejores (C1 markup band, C2 catalog win, Auto).",
    ),
    ToolSpec(
        "catalogo_competencia",
        "/api/promociones/catalogo-competencia/{mla_id}",
        "Competencia de catálogo",
        "Publication panel, catalog competition.",
    ),
    # Product tab
    ToolSpec(
        "producto_detalle",
        "/api/productos/{item_id}/detalle",
        "Producto: detalle",
        "Product detail (sections according to the user's permissions).",
        strip_costs=True,
    ),
    ToolSpec(
        "productos_precios_listas",
        "/api/productos/precios-listas",
        "Productos: precios por lista",
        "Products with their prices in every ML price list.",
        strip_costs=True,
    ),
    # Métricas ML
    ToolSpec(
        "metricas_board",
        "/api/ml-metricas/board",
        "Métricas ML",
        "Métricas ML board: rows, KPI strip and series, canal ml|fuera|todo, costo costo_d|costo, period, "
        "compare, group, sort and every filter of the screen.",
    ),
    ToolSpec(
        "metricas_board_publications",
        "/api/ml-metricas/board/products/{product_item_id}/publications",
        "Métricas ML: publicaciones de un producto",
        "Métricas ML drill-down: a product's publications.",
    ),
    ToolSpec(
        "metricas_board_envios",
        "/api/ml-metricas/board/envios",
        "Métricas ML: por tipo de envío",
        "Métricas ML drill-down by shipping type.",
    ),
    ToolSpec(
        "metricas_board_ranking_marcas",
        "/api/ml-metricas/board/ranking-marcas",
        "Métricas ML: ranking de marcas",
        "Métricas ML's top 5 brands under the board's filters, by sort operations (number of sales: packs or lone "
        "orders)|gross|gross_sin_iva (money)|units|total_gauss|total_gauss_sell|markup|markup_sell (margin sorts only "
        "with the profit view). Every row carries all its figures, `operations` included, whatever the sort.",
    ),
    ToolSpec(
        "metricas_board_vendedores",
        "/api/ml-metricas/board/vendedores",
        "Métricas: resumen por vendedor",
        "Ventas por fuera by salesperson under the board's filters: operations, units, distinct customers, sales "
        "with and without VAT; cost, Total Gauss and markup only with the por fuera profit view.",
    ),
    ToolSpec(
        "metricas_board_clientes",
        "/api/ml-metricas/board/clientes",
        "Métricas: clientes por fuera",
        "Ventas por fuera by customer under the board's filters: units net of returns, sales, purchases, returns, "
        "ticket, change vs the previous period, sale condition, history and rhythm, customer data from the GBP "
        "mirror; cost, Total Gauss and markup only with the por fuera profit view. It is the customers ranking "
        "(Daniela D1): with `marcas` (one or more brands, comma-separated) every figure counts only those brands' "
        "lines, so sorting by sales or units gives which customers buy those brands most (the 'ranking por marcas').",
    ),
    ToolSpec(
        "metricas_board_cliente_compras",
        "/api/ml-metricas/board/clientes/compras",
        "Métricas: compras de un cliente por fuera",
        "One por fuera customer's documents of the period (`cliente` = the key from metricas_board_clientes), newest "
        "first, each with its products: article, brand, units and Venta without and with VAT; returns negative.",
    ),
    ToolSpec(
        "metricas_board_cliente_llamadas",
        "/api/ml-metricas/board/clientes/llamadas",
        "Métricas: llamadas y último contacto de un cliente por fuera",
        "One por fuera customer's Anura phone calls (`cliente` = the key from metricas_board_clientes), newest first: "
        "date and time, incoming or outgoing, answered, duration, internal account, recorded; plus the last contact "
        "by call or WhatsApp and the days since. Whole history: the period filters do not apply. Same permissions "
        "and PM scope as the customer detail; no phone number or name is returned.",
    ),
    ToolSpec(
        "metricas_board_group_nodes",
        "/api/ml-metricas/board/group-nodes",
        "Métricas ML: nodos de grupo",
        "Métricas ML grouped view nodes.",
    ),
    # Sales
    ToolSpec(
        "ventas_ml",
        "/api/ml-ventas-ops/sales",
        "Ventas ML",
        "ML sales with their KPIs.",
        companions={"kpis": "/api/ml-ventas-ops/sales/kpis"},
        main_key="ventas",
    ),
    ToolSpec("venta_ml", "/api/ml-ventas-ops/orders/{order_id}", "Venta ML", "One ML order."),
    ToolSpec(
        "ventas_por_fuera",
        "/api/ventas-fuera-pdf/operaciones",
        "Ventas por fuera",
        "Sales outside ML (GBP). Defaults to the last 30 days.",
        default_period=("desde", "hasta"),
    ),
    ToolSpec(
        "ventas_fuera_cargas",
        "/api/ventas-fuera-pdf/cargas",
        "Ventas por fuera: cargas de PDF",
        "Uploads of GBP sales reports (who, when, salespeople, figures, whether still in force), newest first.",
    ),
    # Publicaciones ML repair runs (admin)
    ToolSpec(
        "pubml_repair_runs",
        "/api/ml-publications/repair/runs",
        "Reparaciones: corridas",
        "Runs of the Publicaciones ML data repair.",
    ),
    ToolSpec(
        "pubml_repair_run", "/api/ml-publications/repair/runs/{run_id}", "Reparaciones: corrida", "One repair run."
    ),
    ToolSpec(
        "pubml_repair_events",
        "/api/ml-publications/repair/events",
        "Reparaciones: eventos",
        "Events of the Publicaciones ML data repair.",
    ),
    # CRM
    ToolSpec(
        "crm_actividad",
        "/api/crm/actividad",
        "CRM: actividad diaria",
        "Each seller's daily activity between `desde` and `hasta` (at most 93 days): every weekday loaded (the manually "
        "typed meetings/visits, emails, observaciones and segment CF/CORPO) or `sin_cargar`, "
        "weekends only when loaded. Without crm.ver_equipo only the caller's own days. An internal call is on the "
        "day of both sellers: for the team's calls use `equipo[].llamadas`, never the sum of the sellers; it "
        "leaves out the sales group's calls nobody is known to have answered (`sin_atribuir`).",
    ),
    ToolSpec(
        "crm_actividad_dia",
        "/api/crm/actividad/{fecha}",
        "CRM: mi actividad del día",
        "The caller's own activity on `fecha`, or `sin_cargar`; with crm.ver_equipo, `usuario_id` reads that "
        "seller's day instead (nothing is written).",
    ),
    ToolSpec(
        "crm_llamadas",
        "/api/crm/llamadas",
        "CRM: registro de llamadas",
        "Every phone call (Anura), one row per real call, between `desde` and `hasta` (Buenos Aires days, the last 7 by "
        "default), filtered by `direccion` (entrante, saliente, interna), `resultado` (atendida, perdida, buzon, menu), "
        "`q` (customer or number), `quien` (`c` plus the `cuenta_id` of a row: that line's calls), `minimo_seg` of "
        "talk or `grabada`: who talked, the customer or number, the path, talk "
        "and wait seconds; plus the totals of the whole filter. Needs clientes.ver_registro_llamadas; the customers' "
        "names show only with clientes.ver.",
    ),
    # CRM pipeline
    ToolSpec(
        "crm_etapas",
        "/api/crm/etapas",
        "CRM: etapas del pipeline",
        "The pipeline's stages in funnel order: name, default probability %, result (abierta, ganada or perdida) "
        "and whether they are active.",
    ),
    ToolSpec(
        "crm_oportunidades",
        "/api/crm/oportunidades",
        "CRM: oportunidades",
        "The pipeline's opportunities (the caller's own; every seller's with crm.ver_equipo), filtered by seller "
        "`usuario_id`, stage `etapa_id`, `resultado`, month of creation `mes` (YYYY-MM) or customer `cust_id`: "
        "customer or company, segment, category, estimated amount ARS, probability, weighted amount, stage, next "
        "action and its date. Overdue next actions first.",
        drop_keys=("whatsapp_chat_id",),  # WhatsApp chats never reach the MCP (ecc2 pre-review)
    ),
    ToolSpec(
        "crm_oportunidad",
        "/api/crm/oportunidades/{oportunidad_id}",
        "CRM: una oportunidad",
        "One opportunity with its history of stage, probability, amount and next-action changes (newest first) and "
        "the customer's last contact by call or WhatsApp.",
        drop_keys=("whatsapp_chat_id",),
    ),
    ToolSpec(
        "crm_pipeline_metricas",
        "/api/crm/pipeline/metricas",
        "CRM: métricas del pipeline",
        "Close rate and funnel per seller and creation month between `desde` and `hasta` (YYYY-MM, at most 12 months; "
        "the caller's own, every seller's with crm.ver_equipo): opportunities open, won and lost, close rate "
        "(won / closed, null with none closed), total, won and open weighted amounts ARS, and the count and amount "
        "per current stage in funnel order; plus per month the total over the rows returned (the whole team only "
        "with crm.ver_equipo and no usuario_id).",
    ),
    # Helpers
    ToolSpec(
        "pms",
        "/api/usuarios/pms",
        "Product managers",
        "Product managers (id, nombre) to resolve a PM by name for the `pms` filters. If a name matches "
        "several PMs, ask the user which one.",
    ),
    # RRHH: the legajo's identity links (CRM D4 §6); the endpoints need rrhh.ver
    ToolSpec(
        "rrhh_unificacion",
        "/api/rrhh/empleados/{empleado_id}/unificacion",
        "Legajo: vendedor, WhatsApp e internos de Anura",
        "The legajo's GBP vendedor (sm_id and name), its company WhatsApp numbers and its Anura internos (a person "
        "may hold several), each with its label. Needs rrhh.ver.",
    ),
    ToolSpec(
        "rrhh_unificacion_opciones",
        "/api/rrhh/unificacion/opciones",
        "Legajo: vendedores, números e internos asignables",
        "The enabled GBP vendedores, the active company WhatsApp numbers and the Anura internos (Anura's accounts and "
        "those seen in the last 90 days, plus the assigned ones, each with its label), each with the legajo that "
        "holds it. Needs rrhh.ver.",
    ),
    ToolSpec(
        "mercadopago_pendientes",
        "/api/mercadopago/pendientes",
        "Mercado Pago: acreditaciones pendientes",
        "What the company's Mercado Pago account still has to receive, by release date (Argentina), in ARS and net of "
        "Mercado Pago's charges: `hoy` (already credited and still pending, apart) and `proximos`, each with sales and "
        "bonuses. From a copy read every 15 minutes (today) or 2 hours (the rest): `leido_at` says when, always tell "
        "it. A day 'incompleto' has no amounts and then `total_pendiente` is null: say so with its `motivo`, never add "
        "up the others as the total. `aparte` counts payments left out and why. The available balance is not known to "
        "us (`saldo_disponible`): never estimate it. Always tell the user the `avisos`. Needs "
        "mercadopago.ver_transferencias.",
    ),
)


class ToolCallError(Exception):
    """A tool failure shown to the model; `status` goes to the audit log (denied | error | limited)."""

    def __init__(self, message: str, status: str = "error") -> None:
        super().__init__(message)
        self.status = status


@dataclass
class BuiltTool:
    spec: ToolSpec
    input_schema: dict[str, Any]
    path_params: tuple[str, ...]
    query_params: tuple[str, ...]
    paging: str | None  # "offset" | "page" | None
    companion_params: dict[str, tuple[str, ...]]
    validator: Draft202012Validator


def _resolve(schema: Any, components: dict[str, Any]) -> Any:
    """Inline `$ref`s so each tool schema stands alone."""
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            return _resolve(copy.deepcopy(components[ref.rsplit("/", 1)[1]]), components)
        return {k: _resolve(v, components) for k, v in schema.items()}
    if isinstance(schema, list):
        return [_resolve(v, components) for v in schema]
    return schema


def operation(openapi: dict[str, Any], path: str) -> dict[str, Any]:
    op = openapi.get("paths", {}).get(path, {}).get("get")
    if op is None:
        raise KeyError(f"no GET {path} in the app")
    return op


def _parameters(openapi: dict[str, Any], path: str) -> list[dict[str, Any]]:
    components = openapi.get("components", {}).get("schemas", {})
    return [_resolve(p, components) for p in operation(openapi, path).get("parameters", [])]


def _cap(prop: dict[str, Any]) -> dict[str, Any]:
    prop = dict(prop)
    prop["maximum"] = min(prop.get("maximum", MAX_PAGE), MAX_PAGE)
    prop["default"] = min(prop.get("default", DEFAULT_PAGE), DEFAULT_PAGE)
    return prop


def build_tool(openapi: dict[str, Any], spec: ToolSpec) -> BuiltTool:
    properties: dict[str, Any] = {}
    required: list[str] = []
    path_params: list[str] = []
    query_params: list[str] = []
    for param in _parameters(openapi, spec.path):
        if param.get("in") not in ("path", "query"):
            continue
        name = param["name"]
        if name in spec.omit:
            continue
        prop = dict(param.get("schema", {}))
        prop.pop("title", None)
        if param.get("description"):
            prop["description"] = param["description"]
        if name in ("limit", "page_size"):
            prop = _cap(prop)
        properties[name] = prop
        if param["in"] == "path":
            path_params.append(name)
            required.append(name)
        else:
            query_params.append(name)
            if param.get("required") and not (spec.default_period and name in spec.default_period):
                required.append(name)
    paging = "offset" if "limit" in query_params else "page" if "page_size" in query_params else None
    if spec.slice_rows is not None and paging is None:
        # Not query params: they never reach the endpoint, run_tool slices the answer with them.
        properties["limit"] = _cap({"type": "integer", "minimum": 1, "description": "Rows per page."})
        properties["offset"] = {"type": "integer", "minimum": 0, "description": "Rows to skip."}
        paging = "offset"
    companion_params = {
        key: tuple(p["name"] for p in _parameters(openapi, path) if p.get("in") == "query")
        for key, path in spec.companions.items()
    }
    properties.update(copy.deepcopy(spec.extra_properties))
    schema: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return BuiltTool(
        spec=spec,
        input_schema=schema,
        path_params=tuple(path_params),
        query_params=tuple(query_params),
        paging=paging,
        companion_params=companion_params,
        validator=Draft202012Validator(schema),
    )


def all_specs() -> tuple[ToolSpec, ...]:
    """The endpoint tools plus the composite ones (imported here: they build on this module)."""
    from app.mcp import mercado, mercadopago, promos_bulk

    return CATALOG + promos_bulk.SPECS + mercado.SPECS + mercadopago.SPECS


def build_catalog(openapi: dict[str, Any]) -> dict[str, BuiltTool]:
    return {spec.name: build_tool(openapi, spec) for spec in all_specs()}


# ---------------------------------------------------------------- execution


def _validate(tool: BuiltTool, arguments: dict[str, Any]) -> dict[str, Any]:
    errors = sorted(tool.validator.iter_errors(arguments), key=lambda e: list(e.path))
    if errors:
        detail = "; ".join((".".join(str(p) for p in e.path) + ": " if e.path else "") + e.message for e in errors[:5])
        raise ToolCallError(f"Argumentos inválidos: {detail}")
    args = dict(arguments)
    if tool.paging == "offset":
        args.setdefault("limit", DEFAULT_PAGE)
        args.setdefault("offset", 0)
    elif tool.paging == "page":
        args.setdefault("page", 1)
        args.setdefault("page_size", DEFAULT_PAGE)
    if tool.spec.default_period:
        start, end = tool.spec.default_period
        today = date.today()
        args.setdefault(end, today.isoformat())
        args.setdefault(start, (today - timedelta(days=29)).isoformat())
    return args


def _path_value(name: str, value: Any) -> str:
    """One path segment, never a way out of it: the app decodes `%2F` before routing, so separators and dot
    segments are refused (encoded or not) instead of being escaped."""
    text = str(value)
    decoded = unquote(unquote(text))
    if not decoded.strip() or decoded.strip() in (".", "..") or any(ch in decoded for ch in "/\\"):
        raise ToolCallError(f"Argumentos inválidos: {name} no es un identificador válido")
    return quote(text, safe="")


def _url(tool: BuiltTool, args: dict[str, Any]) -> str:
    path = tool.spec.path
    for name in tool.path_params:
        path = path.replace("{" + name + "}", _path_value(name, args[name]))
    return path


def _detail(body: bytes) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    if isinstance(data, dict):
        if isinstance(data.get("detail"), str):
            return data["detail"]
        error = data.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        if data.get("detail") is not None:
            return json.dumps(data["detail"], ensure_ascii=False)[:500]
    return ""


async def _get(path: str, params: dict[str, Any], username: str) -> Any:
    status_code, body = await loopback.send_request(path, params, loopback.identity_headers(username))
    if status_code == 200:
        return json.loads(body) if body else None
    detail = _detail(body)
    if status_code in (401, 403):
        raise ToolCallError(f"Sin permiso: {detail or 'la app negó el acceso'}", status="denied")
    if status_code == 404:
        raise ToolCallError(f"No encontrado: {detail or path}")
    if status_code == 422:
        raise ToolCallError(f"Parámetros inválidos: {detail}")
    if status_code == 429:
        raise ToolCallError("Demasiadas consultas: esperá un minuto", status="limited")
    if status_code == 503:
        raise ToolCallError(f"No disponible: {detail}")
    raise ToolCallError(f"Error del servidor ({status_code})")


def matches_promo_filter(promo: dict[str, Any], types: list[str], names: dict[str, list[str]]) -> bool:
    """The Promociones tab filter (frontend `matchesPromoFilter`): type in the chosen ones (none = all) and, when
    names were chosen for that type, the promo's name among them."""
    if types and promo.get("promotion_type") not in types:
        return False
    chosen = names.get(promo.get("promotion_type") or "")
    if not chosen:
        return True
    payload = promo.get("payload")
    name = promo.get("name") or (payload.get("name") if isinstance(payload, dict) else None)
    return name in chosen


async def _promos_item_filtered(tool: BuiltTool, args: dict[str, Any], username: str) -> Any:
    result = await _get(_url(tool, args), {}, username)
    types, names = args.get("promotion_types") or [], args.get("promotion_names") or {}
    if (types or names) and isinstance(result, dict) and isinstance(result.get("promotions"), list):
        kept = [p for p in result["promotions"] if isinstance(p, dict) and matches_promo_filter(p, types, names)]
        result = {**result, "promotions": kept, "count": len(kept)}
    return result


def drop_costs(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: drop_costs(v) for k, v in value.items() if not _COST_KEY.search(str(k))}
    if isinstance(value, list):
        return [drop_costs(v) for v in value]
    return value


def drop_keys(value: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        return {k: drop_keys(v, keys) for k, v in value.items() if k not in keys}
    if isinstance(value, list):
        return [drop_keys(v, keys) for v in value]
    return value


def _cut_strings(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_STRING_CHARS:
        return value[:MAX_STRING_CHARS] + f"… [recortado: {len(value)} caracteres]"
    if isinstance(value, dict):
        return {k: _cut_strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_cut_strings(v) for v in value]
    return value


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def fit(value: Any) -> Any:
    """Cut the biggest list until the answer fits MAX_RESULT_BYTES; say so and how to get the rest."""
    value = _cut_strings(value)
    if _size(value) <= MAX_RESULT_BYTES:
        return value
    container = value if isinstance(value, dict) else {"items": value}
    lists = [k for k, v in container.items() if isinstance(v, list) and v]
    if not lists:
        return {"truncated": True, "aviso": "Respuesta demasiado grande; pedí menos datos."}
    key = max(lists, key=lambda k: _size(container[k]))
    rows = container[key]
    lo, hi = 0, len(rows)
    while lo < hi:  # largest prefix that fits
        mid = (lo + hi + 1) // 2
        if _size({**container, key: rows[:mid]}) <= MAX_RESULT_BYTES - 300:
            lo = mid
        else:
            hi = mid - 1
    return {
        **container,
        key: rows[:lo],
        "truncated": True,
        "aviso": f"Se muestran {lo} de {len(rows)} filas de '{key}'. Pedí menos filas (limit/page_size) o "
        "seguí paginando con offset/page.",
    }


async def run_tool(tool: BuiltTool, arguments: dict[str, Any], username: str, can_see_costs: bool) -> Any:
    """Validate, call the backing endpoint(s) as the user, shape the answer."""
    args = _validate(tool, arguments)
    if tool.spec.runner is not None:
        return fit(await tool.spec.runner(tool, args, username))
    query = {k: v for k, v in args.items() if k in tool.query_params}
    result = await _get(_url(tool, args), query, username)
    if tool.spec.companions:
        merged = {tool.spec.main_key or "data": result}
        for key, path in tool.spec.companions.items():
            sub_query = {k: v for k, v in args.items() if k in tool.companion_params[key]}
            merged[key] = await _get(path, sub_query, username)
        result = merged
    if tool.spec.strip_costs and not can_see_costs:
        result = drop_costs(result)
    if tool.spec.drop_keys:
        result = drop_keys(result, tool.spec.drop_keys)
    if tool.spec.slice_rows is not None and "limit" not in tool.query_params:
        result = slice_rows(result, tool.spec.slice_rows, args["offset"], args["limit"])
    return fit(result)


def slice_rows(value: Any, rows: str, offset: int, limit: int) -> Any:
    """One page of an answer the endpoint does not page, with total and has_more. Rows are the top-level list (""),
    the list under one key ("rows", the rest of the answer kept) or nested in groups ("group.rows", counted across
    groups in order; a group with no row in the page is left out)."""
    if not rows:
        filas = value if isinstance(value, list) else []
        return {
            "items": filas[offset : offset + limit],
            "total": len(filas),
            "offset": offset,
            "has_more": offset + limit < len(filas),
        }
    if "." not in rows:
        if not isinstance(value, dict) or not isinstance(value.get(rows), list):
            return value
        filas = value[rows]
        pagina = filas[offset : offset + limit]
        return {**value, rows: pagina, "total": len(filas), "offset": offset, "has_more": offset + limit < len(filas)}
    grupos_key, filas_key = rows.split(".")
    if not isinstance(value, dict) or not isinstance(value.get(grupos_key), list):
        return value
    grupos, inicio, total = [], 0, 0
    for grupo in value[grupos_key]:
        filas = (grupo.get(filas_key) or []) if isinstance(grupo, dict) else []
        desde, hasta = max(offset - inicio, 0), max(min(offset + limit - inicio, len(filas)), 0)
        if desde < hasta:
            grupos.append({**grupo, filas_key: filas[desde:hasta]})
        inicio += len(filas)
        total += len(filas)
    return {**value, grupos_key: grupos, "total": total, "offset": offset, "has_more": offset + limit < total}


def summarize_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """What the audit log keeps: values cut to 200 chars, lists to 20 items; secrets (the write confirm token)
    are never kept."""
    summary: dict[str, Any] = {}
    for key, value in list(arguments.items())[:40]:
        if key in SECRET_ARGUMENTS:
            summary[str(key)] = "***"
            continue
        if isinstance(value, list):
            value = value[:20]
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, default=str)
        if isinstance(value, str):
            value = value[:200]
        summary[str(key)[:64]] = value
    return summary
