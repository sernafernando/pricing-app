"""Mail E7 (handoffs/mail-imap-plan.md §2): the user's MCP drafts and sends from their own mailboxes.

Both tools are AI writes (owner 14/12, "cuando esté activado el permiso de escribir"): `write_tools` lists them, so
the runtime runs them through every write gate: the `pricing.write` scope, `mcp.escribir`, the kill switch /
"Acciones IA" and the write rate limit (`write_tools._mail`). Then they call the app's endpoints as the user
(`loopback.send_write`, allowlisted), which add the screen's rules: mail.ver for a draft, mail.escribir to send, only
the user's mailboxes, 10 recipients per field. The endpoints mark them origen 'mcp' from the loopback token, never
from the request. Reads are lectura entries (`crm_mail_*`).
"""

from __future__ import annotations

import json
from typing import Any

from mcp.types import ToolAnnotations

from app.mcp import loopback
from app.mcp.tools import BuiltTool, ToolCallError, ToolSpec, build_tool

_REDACCION: dict[str, Any] = {
    "buzon_id": {"type": "integer", "description": "One of your mailboxes (crm_mail_mis_buzones)."},
    "para": {"type": "array", "items": {"type": "string"}, "maxItems": 10, "description": "1 to 10 addresses."},
    "cc": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
    "asunto": {"type": "string", "maxLength": 500},
    "cuerpo": {"type": "string", "maxLength": 200000, "description": "Plain text."},
    "en_respuesta_a": {"type": "integer", "description": "The mail id it answers (keeps the thread)."},
}


def _redaccion(args: dict[str, Any]) -> dict[str, Any]:
    if not args.get("buzon_id") or not args.get("para"):
        raise ToolCallError("Faltan buzon_id y al menos un destinatario en para")
    cuerpo = {
        "buzon_id": args["buzon_id"],
        "para": list(args["para"]),
        "cc": list(args.get("cc") or []),
        "asunto": args.get("asunto", ""),
        "cuerpo": args.get("cuerpo", ""),
    }
    if args.get("en_respuesta_a"):
        cuerpo["en_respuesta_a"] = args["en_respuesta_a"]
    return cuerpo


async def _post(path: str, cuerpo: dict[str, Any], username: str) -> Any:
    status, contenido = await loopback.send_write("POST", path, {}, cuerpo, loopback.identity_headers(username))
    try:
        datos = json.loads(contenido or b"null")
    except ValueError:
        datos = None
    if 200 <= status < 300:
        return datos
    mensaje = None
    if isinstance(datos, dict):
        mensaje = (datos.get("error") or {}).get("message") or datos.get("detail")
    if not isinstance(mensaje, str):
        mensaje = f"La app respondió {status}"
    raise ToolCallError(mensaje, status="denied" if status in (401, 403) else "error")


async def borrador(tool: Any, args: dict[str, Any], username: str) -> Any:
    return await _post("/api/mail/borradores", _redaccion(args), username)


async def enviar(tool: Any, args: dict[str, Any], username: str) -> Any:
    if args.get("borrador_id"):
        cuerpo = {"borrador_id": args["borrador_id"]}
    else:
        cuerpo = _redaccion(args)
    return await _post("/api/mail/enviar", cuerpo, username)


# Built on the mailbox list (no parameters of its own); the runner answers instead of a GET.
SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "mail_borrador",
        "/api/mail/mis-buzones",
        "Mail: guardar un borrador",
        "Save a mail draft in one of your mailboxes (it shows in CRM → Mail → Borradores, marked IA, for you to "
        "review and send). Needs mail.ver.",
        extra_properties=_REDACCION,
        runner=borrador,
    ),
    ToolSpec(
        "mail_enviar",
        "/api/mail/mis-buzones",
        "Mail: enviar",
        "Send a mail from one of your mailboxes now, or one of your drafts by borrador_id. At most 10 recipients per "
        "field, no mass mail. Needs mail.escribir.",
        extra_properties={**_REDACCION, "borrador_id": {"type": "integer", "description": "Send this draft."}},
        runner=enviar,
    ),
)
NAMES = frozenset(s.name for s in SPECS)
# Never read-only: the client asks the person before a draft is saved, and treats a send as a real, outward action.
ANNOTATIONS = {
    "mail_borrador": ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
    ),
    "mail_enviar": ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
}


def build(openapi: dict[str, Any]) -> dict[str, BuiltTool]:
    return {spec.name: build_tool(openapi, spec) for spec in SPECS}
