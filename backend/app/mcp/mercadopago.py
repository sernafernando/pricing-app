"""Mercado Pago transfers as a Pricing MCP tool (handoffs/mercadopago-transferencias-plan.md). It reads the endpoint
as the connected user and, when days of the transfers sent are missing, asks for their report (owner, 28/12)."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from app.mcp import loopback
from app.mcp.tools import BuiltTool, ToolCallError, ToolSpec, _detail
from app.services.mercadopago.informes import ahora

PATH = "/api/mercadopago/transferencias"
INFORMES = "/api/mercadopago/informes"
FALTA = "falta pedir"
ESPERA = timedelta(minutes=15)


def _hora() -> str:
    return f"{ahora() + ESPERA:%H:%M}"


def completando() -> str:
    return (
        "Se pidió de nuevo el informe de días que se habían leído sin cuenta de destino ni referencia: volvé a "
        f"consultar a partir de las {_hora()} para verlas."
    )


def en_preparacion() -> str:
    return (
        "El informe de las enviadas está en preparación en Mercado Pago y puede tardar: no es que no haya "
        f"transferencias. No vuelvas a consultar estas fechas antes de las {_hora()}: repetir cada "
        "pocos segundos no lo apura. Avisale al usuario y seguí con otra cosa."
    )


def _respuesta(status: int, body: bytes) -> Any:
    if status < 300:
        return json.loads(body)
    detail = _detail(body)
    if status in (401, 403):
        raise ToolCallError(f"Sin permiso: {detail or 'la app negó el acceso'}", status="denied")
    raise ToolCallError(detail if isinstance(detail, str) and detail else f"La app respondió {status}")


async def _transferencias(tool: BuiltTool, args: dict[str, Any], username: str) -> Any:
    cabeceras = loopback.identity_headers(username)
    datos = _respuesta(*await loopback.send_request(PATH, args, cabeceras))
    enviadas = datos.get("enviadas")
    if enviadas and (enviadas["completables"] or any(t["estado"] == FALTA for t in enviadas["tramos"])):
        fechas = {"desde": datos["desde"], "hasta": datos["hasta"]}
        try:
            pedido = _respuesta(*await loopback.send_write("POST", INFORMES, {}, fechas, cabeceras))
            enviadas["tramos"] = pedido["tramos"]
            if pedido["completando"]:
                enviadas["completables"] = False
                datos["avisos"].append(completando())
        except ToolCallError as exc:
            if exc.status == "denied":
                raise
            datos["avisos"].append(f"No se pidió el informe de los días que faltan o están incompletos: {exc}")
    if enviadas and any(t["estado"] == "en preparación" for t in enviadas["tramos"]):
        datos["avisos"].insert(0, en_preparacion())
    return datos


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "mercadopago_transferencias",
        PATH,
        "Mercado Pago: transferencias",
        "Transfers received and sent by the company's Mercado Pago account between two dates (Argentina), newest "
        "first, with count and total per direction, state and currency; search by exact `importe` or `operacion` "
        "(Mercado Pago id or bank reference). Received ones are live. Sent ones come from a Mercado Pago report: days "
        "not held yet are asked for by this same call and `enviadas.tramos` says 'en preparación': never read that as "
        "zero. Do NOT call again in a loop: tell the user, and repeat the same dates only after the time given in "
        "`avisos`. 'no disponible' = Mercado Pago does not say "
        "it. `otros` has the extra columns the account chose for its report. Always tell the user the `avisos`. Needs mercadopago.ver_transferencias.",
        runner=_transferencias,
    ),
)
