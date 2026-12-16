"""Modules whose GET endpoints the MCP has not decided on yet (handoffs/mcp-pricing-inventario.md §3 option C).

Each prefix is one mount of the app. Its slice moves every GET under it to `lectura.LECTURA` (with the screen
permission), to `tools.EXCLUDED_ROUTES` (with a reason) or to a curated tool, then removes the prefix here. A GET
under a prefix not listed here (a new module) must be decided before CI passes (tests/mcp/test_mcp_lectura.py)."""

PENDIENTES: tuple[str, ...] = (
    "/api/administracion-caja",
    "/api/administracion/bancos",
    "/api/claims-dashboard",
    "/api/clientes",
    "/api/consultas",
    "/api/cuentas-corrientes",
    "/api/ml-ads",
    "/api/ml-bot",
    "/api/rma-control-deposito",
    "/api/rma-proveedores",
    "/api/rma-seguimiento",
    "/api/seriales",
)
