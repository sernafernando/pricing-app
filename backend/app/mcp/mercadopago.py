"""Mercado Pago transfers as a Pricing MCP tool (handoffs/mercadopago-transferencias-plan.md). It reads the endpoint
as the connected user and, when days of the transfers sent are missing, asks for their report (owner, 28/12)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from app.mcp import loopback
from app.mcp.tools import BuiltTool, ToolCallError, ToolSpec, _detail
from app.models.mercadopago import LISTO
from app.services.mercadopago.informes import AR, ahora

PATH = "/api/mercadopago/transferencias"
INFORMES = "/api/mercadopago/informes"
FALTA = "falta pedir"
TARDA = timedelta(hours=3)  # what the only report measured took (gbs, 28/12)
COMPLETANDO = (
    "Se pidió de nuevo el informe de días que se habían leído sin cuenta de destino ni referencia: puede tardar varias horas. "
    "No hace falta volver a consultar enseguida."
)


def _dias(tramo: dict[str, Any]) -> str:
    desde, hasta = (f"{date.fromisoformat(tramo[d]):%d/%m}" for d in ("desde", "hasta"))
    return f"El {desde}" if desde == hasta else f"Del {desde} al {hasta}"


def _cuando(momento: datetime) -> str:
    return f"{momento.astimezone(AR):%d/%m a las %H:%M}"


def en_preparacion(tramos: list[dict[str, Any]]) -> list[str]:
    """Per stretch being made: when it was asked for and from when it is worth asking again."""
    avisos = []
    for tramo in tramos:
        if tramo["estado"] != "en preparación":
            continue
        if not tramo["pedido_at"]:
            avisos.append(
                f"{_dias(tramo)}: Mercado Pago ya hizo el informe de las enviadas y se está leyendo. Volvé a consultar "
                "en unos minutos; no es que no haya transferencias."
            )
            continue
        pedido = datetime.fromisoformat(tramo["pedido_at"])
        desde = pedido + TARDA if pedido + TARDA > ahora() else ahora() + timedelta(hours=1)
        avisos.append(
            f"{_dias(tramo)}: el informe de las enviadas está en preparación en Mercado Pago, pedido el "
            f"{_cuando(pedido)}, y puede tardar varias horas. No es que no haya transferencias. No vuelvas a consultar "
            f"estas fechas antes del {_cuando(desde)} (hora argentina): repetir no lo apura y Pricing lo lee solo "
            "cuando esté. Avisale al usuario y seguí con otra cosa."
        )
    return avisos


def avisos_de_espera(tramos: list[dict[str, Any]]) -> list[str]:
    """Per stretch whose last report failed: why, and from when another can be asked, in Argentina time."""
    avisos = []
    for tramo in tramos:
        if not tramo["reintentar_desde"]:
            continue
        que = "completar la cuenta de destino y la referencia" if tramo["estado"] == LISTO else "traer las enviadas"
        avisos.append(
            f"{_dias(tramo)} no se pudieron {que}: {(tramo['motivo'] or 'sin motivo informado').rstrip('.')}. "
            f"Se puede volver a pedir desde el {_cuando(datetime.fromisoformat(tramo['reintentar_desde']))} (hora argentina)."
        )
    return avisos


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
    if enviadas and (
        enviadas["completables"] or any(t["estado"] == FALTA or t["reintentar_desde"] for t in enviadas["tramos"])
    ):
        fechas = {"desde": datos["desde"], "hasta": datos["hasta"]}
        try:
            pedido = _respuesta(*await loopback.send_write("POST", INFORMES, {}, fechas, cabeceras))
            enviadas["tramos"] = pedido["tramos"]
            if pedido["completando"]:
                enviadas["completables"] = False
                datos["avisos"].append(COMPLETANDO)
        except ToolCallError as exc:
            if exc.status == "denied":
                raise
            datos["avisos"].append(f"No se pidió el informe de los días que faltan o están incompletos: {exc}")
    if enviadas:
        datos["avisos"][:0] = avisos_de_espera(enviadas["tramos"]) + en_preparacion(enviadas["tramos"])
    return datos


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "mercadopago_transferencias",
        PATH,
        "Mercado Pago: transferencias",
        "Transfers received and sent by the company's Mercado Pago account between two dates (Argentina), newest "
        "first, with count and total per direction, state and currency; search by exact `importe` or `operacion` "
        "(Mercado Pago id or bank reference). Received ones are live. Sent ones come from a Mercado Pago report: days "
        "not held yet are asked for by this same call and `enviadas.tramos` says 'en preparación' (it can take several hours): never read that as "
        "zero. Do NOT call again in a loop: tell the user, and repeat the same dates only after the time given in "
        "`avisos`. If a report failed, `avisos` says why and from which day and hour (Argentina) it can be asked again: "
        "tell the user both. 'no disponible' = Mercado Pago does not say "
        "it. `otros` has the extra columns the account chose for its report. Always tell the user the `avisos`. Needs mercadopago.ver_transferencias.",
        runner=_transferencias,
    ),
)
