"""Nubimetrics market data as Pricing MCP tools (handoffs/nubimetrics-plan.md PR-MCP, owner L5).

Curated and read-only, over GET /api/nubimetrics/mercado as the connected user, so the app's own gates apply:
`nubimetrics.ver`, the company's day and hour budget, the switch, and each user's new searches an hour (an LLM loop
cannot spend the day; a cached search is free). The tools never ask to refresh, so a search already made is always
answered from the cache. Every failure but a missing permission or a bad argument answers "Sin datos de mercado" with
the app's plain reason, so the model goes on without market data instead of failing (owner L7: if Nubimetrics cuts
us, nothing breaks). Our own stock, sales and prices come from the product tools, matched by the same EAN.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.mcp import loopback
from app.mcp.tools import BuiltTool, ToolCallError, ToolSpec, _detail

PATH = "/api/nubimetrics/mercado"
SIN_DATOS = "Sin datos de mercado"
SIN_MOTIVO = "Nubimetrics no respondió"
TOP = 15
OTROS = 5
NOTA = (
    "Cifras aprox. de Nubimetrics (estimaciones del mercado de MercadoLibre, no ventas exactas), sobre la ventana "
    "desde-hasta; unidades_por_dia = unidades / días de la ventana."
)
_ARGUMENTOS = ("titulo", "marca", "categoria")


async def _mercado(args: dict[str, Any], username: str) -> dict[str, Any] | str:
    """The endpoint's answer, or the reason there is no market data. A missing permission or a bad argument is an
    error: the first is the app's gate, the second something the model can fix."""
    query = {k: args[k] for k in _ARGUMENTOS if args.get(k) is not None}
    status, body = await loopback.send_request(PATH, query, loopback.identity_headers(username))
    if status == 200:
        return json.loads(body)
    detail = _detail(body)
    if status in (401, 403):
        raise ToolCallError(f"Sin permiso: {detail or 'la app negó el acceso'}", status="denied")
    if status == 422:
        raise ToolCallError(f"Parámetros inválidos: {detail}")
    return detail or SIN_MOTIVO


def _sin_datos(motivo: str) -> dict[str, Any]:
    return {"mensaje": SIN_DATOS, "motivo": motivo}


def _cabecera(datos: dict[str, Any]) -> dict[str, Any]:
    return {
        "aproximado": True,
        "nota": NOTA,
        "ventana": {"desde": datos.get("desde"), "hasta": datos.get("hasta"), "dias": datos.get("dias")},
        "total_publicaciones": datos.get("total_publicaciones"),
        "obtenido_en": datos.get("obtenido_en"),
    }


async def _buscar(tool: BuiltTool, args: dict[str, Any], username: str) -> Any:
    datos = await _mercado(args, username)
    if isinstance(datos, str):
        return _sin_datos(datos)
    return {
        **_cabecera(datos),
        "modelos": (datos.get("modelos") or [])[:TOP],
        "publicaciones": (datos.get("publicaciones") or [])[:TOP],
    }


def _ean(valor: Any) -> str:
    return str(valor or "").strip().lstrip("0")


def _modelo(valor: Any) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(valor or "").upper())


async def _producto(tool: BuiltTool, args: dict[str, Any], username: str) -> Any:
    ean, modelo = _ean(args.get("ean")), _modelo(args.get("modelo"))
    if not ean and not modelo:
        raise ToolCallError("Argumentos inválidos: pasá `ean` o `modelo` del producto")
    datos = await _mercado(args, username)
    if isinstance(datos, str):
        return _sin_datos(datos)

    def coincide(nombre: Any, gtins: list[Any]) -> bool:
        return bool((modelo and _modelo(nombre) == modelo) or (ean and ean in {_ean(g) for g in gtins}))

    modelos = datos.get("modelos") or []
    coincidencias = [m for m in modelos if coincide(m.get("modelo"), m.get("gtins") or [])]
    nombres = {m.get("modelo") for m in coincidencias}
    publicaciones = [
        p
        for p in datos.get("publicaciones") or []
        if p.get("modelo") in nombres or coincide(p.get("modelo"), [p.get("gtin")])
    ]
    respuesta = {**_cabecera(datos), "coincidencias": coincidencias, "publicaciones": publicaciones[:TOP]}
    if not coincidencias:
        respuesta["aviso"] = (
            "Ningún modelo del mercado coincide con ese EAN o modelo en esta búsqueda: probá otro título o la marca."
        )
        respuesta["otros_modelos"] = modelos[:OTROS]
    return respuesta


_COMUN = (
    "Searches Nubimetrics' MercadoLibre market by listing title words (`titulo`, e.g. 'hex s'), optionally `marca` "
    "and a leaf `categoria` (MLA id), including products we do not sell. Figures are approximate (aprox.) over the "
    "window desde-hasta. Answers are cached 3 days and a cached search is free; each user has a few new searches an "
    "hour, so reuse a search instead of rephrasing it. If the answer is 'Sin datos de mercado', go on without market "
    "data and tell the user why (`motivo`)."
)

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "mercado_buscar",
        PATH,
        "Mercado (Nubimetrics): buscar",
        _COMUN + " Returns the top models (units, units per day, price min/median/max, sellers, EANs) and the top "
        "listings. Each model's `nuestro` is our product (item_id, codigo, descripcion) when one of its EANs or its "
        "model is ours, or null when we do not sell it: use it to find what the market sells that we do not. Needs "
        "nubimetrics.ver.",
        omit=("actualizar",),
        runner=_buscar,
    ),
    ToolSpec(
        "mercado_producto",
        PATH,
        "Mercado (Nubimetrics): un producto",
        _COMUN + " Keeps only the market models matching our product's `ean` (as in the ERP code) or `modelo`, with "
        "their listings. For our own stock, sales and price use productos_precios_listas or producto_detalle with "
        "the same EAN. Needs nubimetrics.ver.",
        omit=("actualizar",),
        extra_properties={
            "ean": {"type": "string", "pattern": r"^\s*[0-9]{8,14}\s*$", "description": "Our product's EAN"},
            "modelo": {"type": "string", "maxLength": 60, "description": "Our product's model, e.g. RB750Gr3"},
        },
        runner=_producto,
    ),
)
