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


# Screen permissions of Compras (Administración menu; handoffs/mcp-pricing-inventario.md §5.1).
_VER_OC = ("administracion.ver_ordenes_compra",)
_GESTIONAR_OC = ("administracion.gestionar_ordenes_compra",)
_CC = ("administracion.ver_cuentas_corrientes",)
_DEPOSITO = ("deposito.recibir_mercaderia",)
_PEDIDOS = (*_VER_OC, *_DEPOSITO)
_CHEQUES = ("tesoreria.gestionar_cheques",)
_PAPELERA = ("administracion.eliminar_compras_basura",)
_PROVEEDORES = ("administracion.ver_proveedores", *_VER_OC, *_GESTIONAR_OC)
_C = "/api/administracion/compras"
_P = "/api/administracion/proveedores"


def _compras(path: str, descripcion: str, permiso_ui: tuple[str, ...]) -> Entrada:
    return Entrada(path, "Compras", descripcion, permiso_ui)


# Reviewed endpoints, by key. Each module's slice adds its entries and removes its prefix from PENDIENTES.
LECTURA: dict[str, Entrada] = {
    # Pedidos (purchase orders)
    "compras_pedidos": _compras(f"{_C}/pedidos", "Purchase orders, paginated, with balances and FX", _PEDIDOS),
    "compras_pedidos_pendientes_pago": _compras(
        f"{_C}/pedidos/pendientes-pago", "Approved or partly paid orders with a balance to pay", _VER_OC
    ),
    "compras_pedido": _compras(f"{_C}/pedidos/{{pedido_id}}", "One order: detail, balance, FX variance", _VER_OC),
    "compras_pedido_adjuntos": _compras(f"{_C}/pedidos/{{pedido_id}}/adjuntos", "Attachments of an order", _VER_OC),
    "compras_pedido_eventos": _compras(f"{_C}/pedidos/{{pedido_id}}/eventos", "Event log of an order", _VER_OC),
    "compras_pedido_documentos_erp": _compras(
        f"{_C}/pedidos/{{pedido_id}}/documentos-erp-imputados", "ERP documents applied to an order", _VER_OC
    ),
    "compras_pedido_facturas_candidatas": _compras(
        f"{_C}/pedidos/{{pedido_id}}/facturas-candidatas", "ERP invoices that could match an order", _GESTIONAR_OC
    ),
    "compras_pedido_oc_candidatas": _compras(
        f"{_C}/pedidos/{{pedido_id}}/oc-candidatas", "ERP purchase orders that could match an order", _GESTIONAR_OC
    ),
    "compras_pedido_orden_compra": _compras(
        f"{_C}/pedidos/{{pedido_id}}/orden-compra/detalle",
        "Lines per depot of an order's ERP purchase order",
        _GESTIONAR_OC,
    ),
    "compras_pedido_recepcion_saldos": _compras(
        f"{_C}/pedidos/{{pedido_id}}/recepcion/saldos", "Reception: what is still to arrive per line", _DEPOSITO
    ),
    "compras_pedido_recepcion_progreso": _compras(
        f"{_C}/pedidos/{{pedido_id}}/recepcion/arribo-progreso", "Reception: arrival progress", _DEPOSITO
    ),
    "compras_pedido_recepcion_eventos": _compras(
        f"{_C}/pedidos/{{pedido_id}}/recepcion/eventos", "Reception: event log", _DEPOSITO
    ),
    # Órdenes de pago
    "compras_ordenes_pago": _compras(f"{_C}/ordenes-pago", "Payment orders, paginated", _VER_OC),
    "compras_orden_pago": _compras(f"{_C}/ordenes-pago/{{op_id}}", "One payment order", _VER_OC),
    "compras_orden_pago_adjuntos": _compras(
        f"{_C}/ordenes-pago/{{op_id}}/adjuntos", "Attachments of a payment order", _VER_OC
    ),
    # Notas de crédito locales
    "compras_ncs": _compras(f"{_C}/ncs-locales", "Local credit notes, paginated", _VER_OC),
    "compras_ncs_disponibles": _compras(
        f"{_C}/ncs-locales/disponibles", "Local credit notes with balance available", _VER_OC
    ),
    "compras_nc": _compras(f"{_C}/ncs-locales/{{nc_id}}", "One local credit note", _VER_OC),
    "compras_nc_adjuntos": _compras(f"{_C}/ncs-locales/{{nc_id}}/adjuntos", "Attachments of a credit note", _VER_OC),
    "compras_nc_eventos": _compras(f"{_C}/ncs-locales/{{nc_id}}/eventos", "Event log of a credit note", _VER_OC),
    "compras_nc_candidatas_erp": _compras(
        f"{_C}/ncs-locales/{{nc_id}}/candidatas-erp", "ERP credit notes that could match a local one", _GESTIONAR_OC
    ),
    "compras_imputaciones": _compras(f"{_C}/imputaciones", "Applications of payments and notes, paginated", _VER_OC),
    # Cuentas corrientes de proveedores y reconciliación
    "compras_cc_proveedor": _compras(
        f"{_C}/cc-proveedor/{{proveedor_id}}", "Supplier account: movements and balance", _CC
    ),
    "compras_cc_proveedor_por_pedido": _compras(
        f"{_C}/cc-proveedor/{{proveedor_id}}/por-pedido", "Supplier account balance per order", _CC
    ),
    "compras_cc_proveedor_facturas_erp": _compras(
        f"{_C}/cc-proveedor/{{proveedor_id}}/facturas-erp-vigentes",
        "Open ERP purchase invoices of a supplier",
        _GESTIONAR_OC,
    ),
    "compras_proveedor_dinero_a_cuenta": _compras(
        f"{_C}/proveedores/{{proveedor_id}}/dinero-a-cuenta", "Money paid on account to a supplier", _CC
    ),
    "compras_proveedor_saldo_a_favor": _compras(
        f"{_C}/proveedores/{{proveedor_id}}/saldo-a-favor-breakdown", "Breakdown of a supplier's credit balance", _CC
    ),
    "compras_reconciliacion": _compras(f"{_C}/reconciliacion", "Reconciliation runs with the ERP", _CC),
    "compras_reconciliacion_metricas": _compras(f"{_C}/reconciliacion/metricas", "Reconciliation metrics", _CC),
    # OC Match, catálogo de documentos, papelera, listas
    "compras_oc_match_jobs": _compras(f"{_C}/oc-match/jobs", "OC Match jobs, paginated", _VER_OC),
    "compras_oc_match_job": _compras(f"{_C}/oc-match/jobs/{{job_id}}", "One OC Match job and its result", _VER_OC),
    "compras_documentos": _compras(f"{_C}/sale-documents", "Catalog of ERP document types (Catálogo SD)", _VER_OC),
    "compras_documentos_faltantes": _compras(
        f"{_C}/sale-documents/faltantes", "ERP document types missing from the catalog", _GESTIONAR_OC
    ),
    "compras_papelera": _compras(f"{_C}/papelera", "Deleted orders and payment orders (trash), paginated", _PAPELERA),
    "compras_papelera_item": _compras(
        f"{_C}/papelera/{{papelera_id}}", "One deleted record with its snapshot", _PAPELERA
    ),
    "compras_usuarios_creado_por": _compras(
        f"{_C}/usuarios-filtro-creado-por", "Users that created orders (filter list)", _PEDIDOS
    ),
    "compras_usuarios_responsable_faltantes": _compras(
        f"{_C}/usuarios-responsable-faltantes", "Users that can be responsible for missing items", _DEPOSITO
    ),
    # Cheques (only with the Cheques tab permission)
    "cheques_chequeras": _compras("/api/administracion/cheques/chequeras", "Cheque books, paginated", _CHEQUES),
    "cheques_lista": _compras("/api/administracion/cheques/cheques", "Cheques, paginated", _CHEQUES),
    "cheques_reporte": _compras("/api/administracion/cheques/cheques/reporte", "Cheques report", _CHEQUES),
    "cheques_cheque": _compras("/api/administracion/cheques/cheques/{cheque_id}", "One cheque", _CHEQUES),
    # Proveedores page
    "proveedores": _compras(_P, "Suppliers, paginated", _PROVEEDORES),
    "proveedores_por_marca": _compras(f"{_P}/buscar-por-marca", "Suppliers of a brand", _PROVEEDORES),
    "proveedor": _compras(f"{_P}/{{proveedor_id}}", "One supplier with its tax summary", _PROVEEDORES),
    "proveedor_datos_fiscales": _compras(f"{_P}/{{proveedor_id}}/datos-fiscales", "Supplier tax data", _PROVEEDORES),
    "proveedor_direcciones": _compras(f"{_P}/{{proveedor_id}}/direcciones", "Supplier addresses", _PROVEEDORES),
    "proveedor_bancos": _compras(f"{_P}/{{proveedor_id}}/bancos", "Supplier bank accounts", _PROVEEDORES),
    "proveedor_contactos": _compras(f"{_P}/{{proveedor_id}}/contactos", "Supplier contacts", _PROVEEDORES),
    "proveedor_marcas": _compras(f"{_P}/{{proveedor_id}}/marcas", "Brands of a supplier", _PROVEEDORES),
    "impuestos": _compras("/api/administracion/impuestos", "Tax types used by suppliers", _PROVEEDORES),
    "impuesto": _compras("/api/administracion/impuestos/{impuesto_id}", "One tax type", _PROVEEDORES),
}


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
