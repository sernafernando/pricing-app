"""Who may call the Productos / admin routers: the permissions of the screens that call each route (security, same
class as #2742). The caller map is in `tests/routers/test_productos_permisos.py`."""

from app.api.endpoints.pricing import PERMISOS_PRECIOS_CALCULO  # noqa: F401 - defined there, next to its peers

# A product's change history and its filters (action types, users): Productos, Tienda and Publicaciones ML's
# Auditoría tab (MCP `_AUDITORIA_FILTROS`), plus /ultimos-cambios.
PERMISOS_AUDITORIA_PRODUCTO = ["productos.ver", "productos.ver_tienda", "ml_ops.ver", "productos.ver_auditoria"]
# /ultimos-cambios and the global audit log.
PERMISO_AUDITORIA = "productos.ver_auditoria"
# The Comisiones / Subcategorías tabs of /admin (the version writes already ask for the ADMIN role inside).
# `/comisiones/calculadas` stays login-only: the Ctrl+P calculator is open to every user.
PERMISO_ADMIN_PANEL = "admin.ver_panel"
# The dynamic stats of the Productos and Tienda lists, and /test-stats-dinamicos.
PERMISOS_STATS_DINAMICOS = ["productos.ver", "productos.ver_tienda", "admin.sincronizar"]
# /test-stats-dinamicos.
PERMISO_STATS = "admin.sincronizar"
