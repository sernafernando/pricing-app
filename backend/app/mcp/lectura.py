"""Generic read access to the whole Pricing app (handoffs/mcp-pricing-inventario.md §3, option C).

Two tools on top of the curated ones:
- `pricing_catalogo` lists the allowlisted GET endpoints the connected user can open, with their parameters;
- `pricing_consultar` runs one of them.

Each allowlist entry (`LECTURA`) is a reviewed GET endpoint plus the permission that opens its screen in the app
(`permiso_ui`, any of them). The rules:
1. Never weaker than the screen. Without `permiso_ui` the call is denied BEFORE the app is called. With it, the real
   endpoint runs in process as the user (`tools.run_tool` over the loopback), so its own checks, PM scope and masking
   still apply.
2. Only allowlisted endpoints, by key: never a free path. Arguments are exactly the endpoint's OpenAPI parameters;
   paging is capped, costs are dropped like the curated tools (`strip_costs`), and answers are bounded (`tools.fit`).
3. GET only. Nothing here can change data.

Modules not reviewed yet are in `lectura_pendientes.PENDIENTES`. tests/mcp/test_mcp_lectura.py keeps every /api GET
decided.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator

from app.mcp import tools
from app.mcp.lectura_pendientes import PENDIENTES

__all__ = ["CATALOGO", "CONSULTAR", "Entrada", "LECTURA", "NAMES", "PENDIENTES", "build", "codigos", "run"]

CATALOGO = "pricing_catalogo"
CONSULTAR = "pricing_consultar"
NAMES = frozenset({CATALOGO, CONSULTAR})
PERMISO_VER_COSTOS = "productos.ver_costos"
CODIGO = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


@dataclass(frozen=True)
class Entrada:
    path: str
    modulo: str
    descripcion: str
    # The permission(s) that open this endpoint's screen or tab in the app: any of them.
    permiso_ui: tuple[str, ...]
    strip_costs: bool = False


# Reviewed endpoints, by key. Each module's slice adds its entries and removes its prefix from PENDIENTES.
LECTURA: dict[str, Entrada] = {}


@dataclass
class LecturaTool(tools.BuiltTool):
    # One built tool per entry (its OpenAPI parameters); empty for the catalog tool.
    lectores: dict[str, tools.BuiltTool] = field(default_factory=dict)


def codigos() -> frozenset[str]:
    """Every screen permission the allowlist names, plus the cost one: what a call needs to know about the user."""
    return frozenset(c for e in LECTURA.values() for c in e.permiso_ui) | {PERMISO_VER_COSTOS}


def _tool(
    name: str, title: str, description: str, schema: dict[str, Any], lectores: dict[str, tools.BuiltTool]
) -> LecturaTool:
    return LecturaTool(
        spec=tools.ToolSpec(name, "", title, description),
        input_schema=schema,
        path_params=(),
        query_params=(),
        paging=None,
        companion_params={},
        validator=Draft202012Validator(schema),
        lectores=lectores,
    )


def build(openapi: dict[str, Any]) -> dict[str, LecturaTool]:
    lectores = {
        clave: tools.build_tool(openapi, tools.ToolSpec(clave, e.path, clave, e.descripcion, strip_costs=e.strip_costs))
        for clave, e in LECTURA.items()
    }
    modulos = sorted({e.modulo for e in LECTURA.values()})
    catalogo = _tool(
        CATALOGO,
        "Pricing: qué más se puede consultar",
        "Lists the other Pricing queries the connected user can run (only the screens they can open): each with "
        "`endpoint` (the key for pricing_consultar), module, description and its parameters as a JSON schema. "
        "Filter by `modulo` or free text `buscar`. Use it before pricing_consultar.",
        {
            "type": "object",
            "properties": {
                "modulo": {"type": "string", **({"enum": modulos} if modulos else {}), "description": "Module."},
                "buscar": {"type": "string", "maxLength": 100, "description": "Text in the key or description."},
            },
            "additionalProperties": False,
        },
        lectores,
    )
    consultar = _tool(
        CONSULTAR,
        "Pricing: consultar",
        "Runs one query listed by pricing_catalogo, as the connected user and with the same permissions as the app: "
        "`endpoint` is its key and `argumentos` its parameters (exactly the ones pricing_catalogo shows). Read only. "
        "Long lists come paginated (limit/offset or page/page_size, at most 50) or cut with `truncated: true`.",
        {
            "type": "object",
            "properties": {
                "endpoint": {"type": "string", **({"enum": sorted(LECTURA)} if LECTURA else {})},
                "argumentos": {"type": "object", "description": "The endpoint's parameters."},
            },
            "required": ["endpoint"],
            "additionalProperties": False,
        },
        lectores,
    )
    return {CATALOGO: catalogo, CONSULTAR: consultar}


def _valida(tool: LecturaTool, arguments: dict[str, Any]) -> dict[str, Any]:
    errors = sorted(tool.validator.iter_errors(arguments), key=lambda e: list(e.path))
    if errors:
        detail = "; ".join((".".join(str(p) for p in e.path) + ": " if e.path else "") + e.message for e in errors[:5])
        raise tools.ToolCallError(f"Argumentos inválidos: {detail}")
    return dict(arguments)


async def run(tool: LecturaTool, arguments: dict[str, Any], username: str, permisos: frozenset[str]) -> Any:
    """`permisos`: the codes of `codigos()` the user holds (resolved fresh by the runtime)."""
    args = _valida(tool, arguments)
    if tool.spec.name == CATALOGO:
        modulo, buscar = args.get("modulo"), (args.get("buscar") or "").casefold()
        filas = [
            {
                "endpoint": clave,
                "modulo": e.modulo,
                "descripcion": e.descripcion,
                "parametros": tool.lectores[clave].input_schema,
            }
            for clave, e in sorted(LECTURA.items())
            if clave in tool.lectores
            and set(e.permiso_ui) & permisos
            and (not modulo or e.modulo == modulo)
            and (not buscar or buscar in f"{clave} {e.modulo} {e.descripcion}".casefold())
        ]
        return tools.fit({"endpoints": filas, "total": len(filas)})
    clave = args["endpoint"]
    entrada, lector = LECTURA.get(clave), tool.lectores.get(clave)
    if entrada is None or lector is None:
        raise tools.ToolCallError(f"Argumentos inválidos: consulta desconocida '{clave}'; usá {CATALOGO}")
    if not set(entrada.permiso_ui) & permisos:
        raise tools.ToolCallError(
            f"Sin permiso: esta consulta es de una pantalla que pide {' o '.join(entrada.permiso_ui)}", status="denied"
        )
    return await tools.run_tool(lector, args.get("argumentos") or {}, username, PERMISO_VER_COSTOS in permisos)
