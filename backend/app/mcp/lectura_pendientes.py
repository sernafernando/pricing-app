"""Modules whose GET endpoints the MCP has not decided on yet (handoffs/mcp-pricing-inventario.md §3 option C).

Each prefix is one mount of the app. Its slice moves every GET under it to `lectura.LECTURA` (with the screen
permission), to `tools.EXCLUDED_ROUTES` (with a reason) or to a curated tool, then removes the prefix here. A GET
under a prefix not listed here (a new module) must be decided before CI passes (tests/mcp/test_mcp_lectura.py)."""

PENDIENTES: tuple[str, ...] = (
    "/api/administracion-caja",
    "/api/administracion/bancos",
    "/api/claims-dashboard",
    "/api/clientes",
    "/api/codigos-postales",
    "/api/consultas",
    "/api/cuentas-corrientes",
    "/api/etiquetas-colecta",
    "/api/etiquetas-envio",
    "/api/free-shipping-alerts",
    "/api/ml-ads",
    "/api/ml-bot",
    "/api/pedidos-local",
    "/api/pedidos-simple",
    "/api/rma-control-deposito",
    "/api/rma-proveedores",
    "/api/rma-seguimiento",
    "/api/seriales",
    "/api/turbo/asignaciones/hoy",
    "/api/turbo/envios",
)
