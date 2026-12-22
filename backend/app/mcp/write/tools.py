"""MCP write tools (delivery 2). Listed and callable only with a `pricing.write` token.

Every write tool is two calls: `modo: "plan"` (what would change, row by row, plus a single-use `confirm_token`)
and `modo: "aplicar"` with that `plan_id` + `confirm_token`. Each order carries its reason (`motivo`) and its own
limits (`limites`) set by the person; the server adds the fixed caps per price change (a drop never over 10%; an
increase over 10% is allowed up to +100% and listed in the plan's `subas_mayores_10` for the person to confirm), the
minimum markup and the C1 band. Every applied row is audited and can be undone (`accion_deshacer`, or "Acciones IA"
in the app), except the Tienda edits (Sugerido, Web Transferencia), which no save can put back exactly, and the first
Clásica load (`clasica_primera_carga`), whose plan also needs the owner's approval in Acciones IA before it applies.
"""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator
from mcp.types import ToolAnnotations

from app.mcp import mail, promo_pick, promos_bulk, tools
from app.mcp.write import families, guards, service, tienda
from app.mcp.write.context import WriteContext, WriteError, in_db

MAX_ITEMS = 50

_TOPES = (
    f"Bajas: máximo -{guards.HARD_CAP_PCT:g}% por cambio. Subas de más de {guards.HARD_CAP_PCT:g}% se permiten "
    f"(hasta +{guards.SUBA_MAX_PCT:g}%): el plan las lista en subas_mayores_10 con precio anterior, nuevo y %; "
    "mostráselas a la persona y aplicá solo si las confirma."
)

_LIMITES = {
    "type": "object",
    "description": (
        "Límites de ESTA orden, dichos por la persona (nunca inventados): max_items (siempre), max_cambio_pct "
        "(precios, 0 < x <= 100), min_markup_pct (precios y promos), opcionales max_baja_pct / max_suba_pct. Sin "
        "ellos la herramienta responde faltan_limites."
    ),
    "properties": {
        "max_items": {"type": "integer", "minimum": 1},
        "max_cambio_pct": {"type": "number"},
        "min_markup_pct": {"type": "number"},
        "max_baja_pct": {"type": "number", "minimum": 0},
        "max_suba_pct": {"type": "number", "minimum": 0},
    },
    "additionalProperties": False,
}

WRITE_PROPERTIES: dict[str, Any] = {
    "modo": {
        "type": "string",
        "enum": ["plan", "aplicar"],
        "description": "plan: muestra qué cambiaría y devuelve plan_id + confirm_token. aplicar: ejecuta ese plan.",
    },
    "plan_id": {"type": "string", "maxLength": 40, "description": "modo aplicar: el plan_id del plan."},
    "confirm_token": {
        "type": "string",
        "maxLength": 100,
        "description": "modo aplicar: el confirm_token del plan (un solo uso, 15 minutos).",
    },
    "motivo": {
        "type": "string",
        "maxLength": 500,
        "description": "modo plan: por qué se hace el cambio (obligatorio).",
    },
    "limites": _LIMITES,
}

_MLA = {"type": "string", "pattern": r"^MLA\d+$"}
_PRECIO = {"type": "number", "exclusiveMinimum": 0}
_LISTA = {"type": "string", "enum": ["web", "pvp"], "default": "web", "description": "Lista: web (ML) o pvp."}


def _items(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 1,
        "maxItems": MAX_ITEMS,
        "items": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
    }


def _destructive(destructive: bool) -> ToolAnnotations:
    return ToolAnnotations(readOnlyHint=False, destructiveHint=destructive, idempotentHint=True, openWorldHint=True)


READ_AUDIT = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

Planner = Callable[[WriteContext, dict[str, Any], tools.BuiltTool], Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True)
class WriteToolSpec:
    name: str
    title: str
    description: str
    kind: str
    annotations: ToolAnnotations
    properties: dict[str, Any] = field(default_factory=dict)
    planner: Planner | None = None
    # Tools that take the Publicaciones ML filters: their schema is derived from that endpoint (like the read tool).
    filters_path: str | None = None
    # The plan also needs the approval of a user holding service.PERMISO_APROBAR before it can be applied.
    aprobacion: bool = False


# ---------------------------------------------------------------- planners


async def _plan_promo_aplicar(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    return [await families.plan_promo_aplicar(ctx, item) for item in args["items"]]


async def _plan_promo_quitar(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    return [await families.plan_promo_quitar(ctx, item) for item in args["items"]]


async def _plan_mejoras(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    """`promos_publicaciones` with the same filters, then one enroll per row whose best promo improves the current
    markup by at least `min_mejora_puntos` POINTS of markup (improvement.points of that tool; L14: "mejoran x%"
    means x points, e.g. 12% -> 17% is 5)."""
    if tool.paging == "offset":
        args = {"limit": tools.DEFAULT_PAGE, "offset": 0, **args}
    table = await promos_bulk.run(tool, args, ctx.username)
    if table.get("needs_choice"):
        raise WriteError("elegir_pm", table["message"])
    rows = []
    for item in table.get("rows") or []:
        best, improvement = item.get("best"), item.get("improvement") or {}
        points = promo_pick.finite_or_none(improvement.get("points"))
        if not best or points is None or points < args["min_mejora_puntos"]:
            continue
        wanted = {"mla": item["item_id"], "promotion_id": best["promotion_id"], "promotion_type": best["type"]}
        if best["type"] not in families.SMART_LIKE:
            wanted["deal_price"] = best.get("price")
        row = await families.plan_promo_aplicar(ctx, wanted)
        row["mejora"] = improvement
        rows.append(row)
    if not rows:
        raise WriteError(
            "sin_filas",
            f"ninguna publicación de esta página mejora {args['min_mejora_puntos']:g} puntos de markup o más",
        )
    return rows


async def _plan_estado(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    return await families.plan_estado(ctx, list(dict.fromkeys(args["item_ids"])), args["status"])


async def _plan_precio_lista(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    lista = args.get("lista_tipo", "web")
    return [await families.plan_precio_lista(ctx, item, lista) for item in args["items"]]


async def _plan_markup(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    markup = float(args["markup_objetivo"])
    return [await families.plan_markup_masivo(ctx, int(i), markup) for i in dict.fromkeys(args["item_ids"])]


async def _plan_cuotas(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    lista = args.get("lista_tipo", "web")
    return [await families.plan_precio_cuota(ctx, item, lista) for item in args["items"]]


async def _plan_mayorista(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    return [await families.plan_mayorista(ctx, args["mla"], args["tramos"])]


async def _require(ctx: WriteContext, permiso: str) -> None:
    """The /tienda save's own permission, read fresh before planning (the save checks it again at apply)."""
    if not await in_db(tienda.may_edit, ctx.usuario_id, permiso):
        raise WriteError("denegada", f"falta el permiso {permiso}", 403)


async def _plan_sugerido(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    await _require(ctx, tienda.PERMISO_SUGERIDO)
    return [await families.plan_suggested(ctx, item) for item in args["items"]]


async def _plan_web(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    await _require(ctx, tienda.PERMISO_WEB)
    return [await families.plan_web_transfer(ctx, item) for item in args["items"]]


async def _plan_primera_clasica(ctx: WriteContext, args: dict[str, Any], tool: tools.BuiltTool) -> list[dict[str, Any]]:
    return [await families.plan_primera_clasica(ctx, item) for item in args["items"]]


# ---------------------------------------------------------------- catalog

SPECS: tuple[WriteToolSpec, ...] = (
    WriteToolSpec(
        "promo_aplicar",
        "Aplicar promos",
        "Inscribe publicaciones en promos de ML (SMART, PRE_NEGOTIATED, PRICE_MATCHING al precio de ML; "
        "SELLER_CAMPAIGN / DEAL con deal_price o el sugerido). Primero modo plan, después aplicar con el token.",
        guards.KIND_PROMO,
        _destructive(False),
        {
            "items": _items(
                {
                    "mla": _MLA,
                    "promotion_id": {"type": "string", "minLength": 1, "maxLength": 100},
                    "promotion_type": {"type": "string", "minLength": 1, "maxLength": 40},
                    "deal_price": _PRECIO,
                },
                ["mla", "promotion_id", "promotion_type"],
            )
        },
        _plan_promo_aplicar,
    ),
    WriteToolSpec(
        "promo_quitar",
        "Quitar promos",
        "Saca publicaciones de una promo aplicada. Primero modo plan, después aplicar con el token.",
        guards.KIND_PROMO,
        _destructive(True),
        {
            "items": _items(
                {
                    "mla": _MLA,
                    "promotion_id": {"type": "string", "minLength": 1, "maxLength": 100},
                    "promotion_type": {"type": "string", "minLength": 1, "maxLength": 40},
                },
                ["mla", "promotion_id", "promotion_type"],
            )
        },
        _plan_promo_quitar,
    ),
    WriteToolSpec(
        "promos_aplicar_mejoras",
        "Aplicar las promos que mejoran x%",
        '"Aplicá todas las que mejoran x%": toma los mismos filtros que promos_publicaciones (una página: limit / '
        "offset) y planea inscribir la mejor promo de cada publicación cuya mejora (improvement.points, puntos de "
        'markup: de 12% a 17% son 5) sea >= min_mejora_puntos. "Mejoran x%" significa x puntos de markup. Primero modo plan, después aplicar con el token.',
        guards.KIND_PROMO,
        _destructive(False),
        {
            "min_mejora_puntos": {
                "type": "number",
                "minimum": 0,
                "description": "modo plan: mejora mínima en puntos de markup (de 12% a 17% son 5) para incluir la publicación.",
            }
        },
        _plan_mejoras,
        filters_path=promos_bulk.ITEMS_PATH,
    ),
    WriteToolSpec(
        "publicaciones_estado",
        "Pausar o activar publicaciones",
        "Pausa (paused) o activa (active) publicaciones de ML. Primero modo plan, después aplicar con el token.",
        guards.KIND_ESTADO,
        _destructive(True),
        {
            "status": {"type": "string", "enum": ["paused", "active"]},
            "item_ids": {"type": "array", "minItems": 1, "maxItems": MAX_ITEMS, "items": _MLA},
        },
        _plan_estado,
    ),
    WriteToolSpec(
        "precio_lista_cambiar",
        "Cambiar precio de lista",
        "Cambia el precio de lista (clásica, web o pvp) de productos; las cuotas se recalculan como en la app. "
        f"{_TOPES} Primero modo plan, después aplicar con el token.",
        guards.KIND_PRECIO,
        _destructive(True),
        {
            "items": _items({"item_id": {"type": "integer", "minimum": 1}, "precio": _PRECIO}, ["item_id", "precio"]),
            "lista_tipo": _LISTA,
        },
        _plan_precio_lista,
    ),
    WriteToolSpec(
        "precios_markup_masivo",
        "Precio de lista por markup (masivo)",
        "Lleva el precio de lista ML Clásica de hasta 100 productos al markup objetivo (mismo cálculo que la acción "
        f"masiva de la app). {_TOPES} Primero plan, después aplicar.",
        guards.KIND_PRECIO,
        _destructive(True),
        {
            "item_ids": {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "integer", "minimum": 1}},
            "markup_objetivo": {"type": "number", "minimum": -100},
        },
        _plan_markup,
    ),
    WriteToolSpec(
        "precio_cuotas_cambiar",
        "Cambiar precio de cuotas",
        "Cambia el precio de una cuota (3, 6, 9, 12) de productos, web o pvp. "
        f"{_TOPES} Primero modo plan, después aplicar con el token.",
        guards.KIND_PRECIO,
        _destructive(True),
        {
            "items": _items(
                {
                    "item_id": {"type": "integer", "minimum": 1},
                    "tipo_cuota": {"type": "string", "enum": ["3", "6", "9", "12"]},
                    "precio": _PRECIO,
                },
                ["item_id", "tipo_cuota", "precio"],
            ),
            "lista_tipo": _LISTA,
        },
        _plan_cuotas,
    ),
    WriteToolSpec(
        "precio_mayorista_cambiar",
        "Cambiar precios mayoristas (PxQ)",
        "Cambia el precio unitario de tramos EXISTENTES (por cantidad mínima) de una publicación y los publica en ML. "
        f"Por tramo: {_TOPES} Primero modo plan, después aplicar con el token.",
        guards.KIND_PRECIO,
        _destructive(True),
        {
            "mla": _MLA,
            "tramos": {
                "type": "array",
                "minItems": 1,
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "properties": {"cantidad_minima": {"type": "integer", "minimum": 1}, "precio_unitario": _PRECIO},
                    "required": ["cantidad_minima", "precio_unitario"],
                    "additionalProperties": False,
                },
            },
        },
        _plan_mayorista,
    ),
    WriteToolSpec(
        "tienda_sugerido_cambiar",
        "Cambiar markup Sugerido (Tienda)",
        "Cambia el markup Sugerido individual de productos, como al editarlo en Tienda (el precio Sugerido es "
        f"markup Clásica + Sugerido sobre el costo). Topes y límites sobre el precio Sugerido: {_TOPES} Pide "
        "productos.gestionar_markups_tienda. No se deshace con accion_deshacer. Primero modo plan, después aplicar.",
        guards.KIND_PRECIO,
        _destructive(True),
        {
            "items": _items(
                {"item_id": {"type": "integer", "minimum": 1}, "markup_sugerido": {"type": "number", "minimum": -100}},
                ["item_id", "markup_sugerido"],
            )
        },
        _plan_sugerido,
    ),
    WriteToolSpec(
        "tienda_web_transferencia_cambiar",
        "Cambiar % Web Transferencia (Tienda)",
        "Cambia el % de Web Transferencia (markup Clásica + %) de productos que ya participan, como al editarlo en "
        "Tienda; no activa ni desactiva y deja igual 'preservar %' y 'sigue Clásica'. Topes y límites sobre el "
        f"precio Web Transferencia: {_TOPES} Pide productos.toggle_web_transferencia. No se deshace con "
        "accion_deshacer. Primero modo plan, después aplicar.",
        guards.KIND_PRECIO,
        _destructive(True),
        {
            "items": _items(
                {
                    "item_id": {"type": "integer", "minimum": 1},
                    "porcentaje_markup": {"type": "number", "minimum": -100},
                },
                ["item_id", "porcentaje_markup"],
            )
        },
        _plan_web,
    ),
    WriteToolSpec(
        "clasica_primera_carga",
        "Primera carga de precio Clásica",
        "Carga el PRIMER precio ML Clásica (web) de productos con costo y sin precio Clásica, con el cálculo normal "
        "desde el costo para el markup pedido (el mismo de la acción masiva de markup); con la Clásica, el producto "
        "pasa a tener precio Sugerido en Tienda. Esta vía nunca pisa una Clásica existente (esos productos quedan "
        "bloqueados: para cambiarla usá precio_lista_cambiar o precios_markup_masivo). El plan muestra por producto "
        "costo, precio Clásica propuesto, markup y el Sugerido que resulta. Necesita que una persona con el permiso "
        f"{service.PERMISO_APROBAR} (los administradores) lo apruebe en la app, Acciones IA → Por aprobar (la IA nunca "
        "aprueba; quien lo pidió puede aprobarlo): antes de eso aplicar responde sin_aprobar "
        "y no escribe nada; el plan vale 24 horas. Sin tope de % (no hay precio anterior): sí el min_markup_pct de la "
        "orden y la banda C1. No se deshace con accion_deshacer. Primero modo plan, después aplicar.",
        guards.KIND_PRIMERA,
        _destructive(False),
        {
            "items": _items(
                {"item_id": {"type": "integer", "minimum": 1}, "markup": {"type": "number", "minimum": -100}},
                ["item_id", "markup"],
            )
        },
        _plan_primera_clasica,
        aprobacion=True,
    ),
    WriteToolSpec(
        "acciones_recientes",
        "Acciones IA recientes",
        "Tus últimas acciones de escritura (lo que cambió, antes/después, resultado, si se deshizo), más nuevas "
        "primero. Sirve para elegir qué deshacer.",
        "lectura",
        READ_AUDIT,
        {
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
            "plan_id": {"type": "string", "maxLength": 40},
            "tool": {"type": "string", "maxLength": 64},
            "resultado": {"type": "string", "enum": list(families.RESULTADOS)},
        },
    ),
    WriteToolSpec(
        "accion_deshacer",
        "Deshacer acciones",
        "Deshace acciones tuyas (accion_ids) o un plan entero (deshacer_plan_id): vuelve al valor de antes si nada "
        "cambió desde la acción. Mismo flujo: modo plan (con motivo), después aplicar con el token.",
        "deshacer",
        _destructive(True),
        {
            "accion_ids": {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "integer", "minimum": 1}},
            "deshacer_plan_id": {
                "type": "string",
                "maxLength": 40,
                "description": "Deshacer todas las filas de ese plan.",
            },
        },
    ),
)

SPECS_BY_NAME = {spec.name: spec for spec in SPECS}
# The mail tools (mail-imap E7) are writes too: the runtime sends them through every write gate (`_mail`).
NAMES = frozenset(SPECS_BY_NAME) | mail.NAMES
ANNOTATIONS = {**{spec.name: spec.annotations for spec in SPECS}, **mail.ANNOTATIONS}


def _built(spec: WriteToolSpec, openapi: dict[str, Any]) -> tools.BuiltTool:
    extra = copy.deepcopy(spec.properties)
    if spec.name not in ("acciones_recientes",):
        extra.update(copy.deepcopy(WRITE_PROPERTIES))
        if spec.name == "accion_deshacer":
            extra.pop("limites")
    tool_spec = tools.ToolSpec(spec.name, spec.filters_path or "", spec.title, spec.description, extra_properties=extra)
    if spec.filters_path:
        built = tools.build_tool(openapi, tool_spec)
        built.input_schema["required"] = ["modo"]
        built.validator = Draft202012Validator(built.input_schema)
        return built
    schema: dict[str, Any] = {"type": "object", "properties": extra, "additionalProperties": False}
    if spec.name != "acciones_recientes":
        schema["required"] = ["modo"]
    return tools.BuiltTool(
        spec=tool_spec,
        input_schema=schema,
        path_params=(),
        query_params=(),
        paging=None,
        companion_params={},
        validator=Draft202012Validator(schema),
    )


def build_catalog(openapi: dict[str, Any]) -> dict[str, tools.BuiltTool]:
    return {**{spec.name: _built(spec, openapi) for spec in SPECS}, **mail.build(openapi)}


# ---------------------------------------------------------------- execution


def _validate(tool: tools.BuiltTool, arguments: dict[str, Any]) -> dict[str, Any]:
    arguments = {key: value for key, value in arguments.items() if value is not None}  # null = not sent
    errors = sorted(tool.validator.iter_errors(arguments), key=lambda e: list(e.path))
    if errors:
        detail = "; ".join((".".join(str(p) for p in e.path) + ": " if e.path else "") + e.message for e in errors[:5])
        raise WriteError("argumentos_invalidos", detail)
    return dict(arguments)


def _missing(args: dict[str, Any], spec: WriteToolSpec) -> list[str]:
    if spec.name == "accion_deshacer":
        return [] if args.get("accion_ids") or args.get("deshacer_plan_id") else ["accion_ids o deshacer_plan_id"]
    if spec.filters_path:
        return [] if args.get("min_mejora_puntos") is not None else ["min_mejora_puntos"]
    return [key for key in spec.properties if key not in ("lista_tipo", "deal_price") and args.get(key) is None]


def _with_next_step(plan: dict[str, Any]) -> dict[str, Any]:
    if plan.get("plan_id"):
        plan["siguiente_paso"] = (
            "Mostrale a la persona las filas (antes, después, bloqueadas y por qué). Solo si confirma, llamá a la "
            "misma herramienta con modo 'aplicar', plan_id y confirm_token."
        )
        if plan.get("requiere_aprobacion"):
            plan["siguiente_paso"] += (
                " Antes, alguien con el permiso tiene que aprobar el plan en la app (Acciones IA → Por aprobar); guardá plan_id y "
                "confirm_token para aplicarlo cuando esté aprobado."
            )
    return plan


def _recent(db: Any, ctx: WriteContext, args: dict[str, Any]) -> dict[str, Any]:
    service.check_reader(db, ctx)
    return service.list_actions(
        db,
        usuario_id=ctx.usuario_id,
        tool=args.get("tool"),
        resultado=args.get("resultado"),
        plan_id=args.get("plan_id"),
        limit=args.get("limit", 20),
        offset=args.get("offset", 0),
    )


def _gates(db: Any, ctx: WriteContext) -> None:
    guards.check_access(db, ctx)  # pricing.write scope + mcp.escribir
    guards.check_enabled(db)  # the kill switch and "Acciones IA"


async def _mail(tool: tools.BuiltTool, arguments: dict[str, Any], ctx: WriteContext) -> Any:
    """A mail draft or send (owner 14/12: AI sending passes EVERY write gate): the same access and kill switch as
    any AI write and the write rate limit, then the app's endpoint as the user, which also requires mail.ver /
    mail.escribir and the user's own mailbox."""
    await in_db(_gates, ctx)
    if guards.write_rate_limited(ctx.usuario_id):
        raise WriteError("limitada", "demasiadas escrituras: esperá un minuto", 429)
    return await tool.spec.runner(tool, arguments, ctx.username)


async def run(tool: tools.BuiltTool, arguments: dict[str, Any], ctx: WriteContext) -> Any:
    """Run one write tool; WriteError is the caller's to show (code + message)."""
    if tool.spec.name in mail.NAMES:
        return await _mail(tool, arguments, ctx)
    spec = SPECS_BY_NAME[tool.spec.name]
    args = _validate(tool, arguments)
    if spec.name == "acciones_recientes":
        return await in_db(_recent, ctx, args)
    if args["modo"] == "aplicar":
        try:
            return await service.apply_plan(ctx, spec.name, args.get("plan_id"), args.get("confirm_token"))
        except WriteError as exc:
            if exc.code == "ya_aplicado" and exc.result is not None:
                return {**exc.result, "aviso": "Este plan ya se había aplicado: no se escribió nada nuevo."}
            raise
    if spec.name == "accion_deshacer":
        plan = await service.plan_undo(
            ctx, args.get("motivo"), args.get("accion_ids"), args.get("deshacer_plan_id"), own_only=True
        )
        return _with_next_step(plan)
    planner = spec.planner
    assert planner is not None

    async def build_rows() -> list[dict[str, Any]]:
        missing = _missing(args, spec)
        if missing:
            raise WriteError("argumentos_invalidos", f"modo plan necesita: {', '.join(missing)}")
        return await planner(ctx, args, tool)

    plan = await service.plan_order(
        ctx, spec.name, spec.kind, args.get("motivo"), args.get("limites"), build_rows, spec.aprobacion
    )
    return _with_next_step(plan)
