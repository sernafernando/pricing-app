"""Who may call the last routes that only asked for a login: the permissions of the screens that call each one
(security, same class as #2742). The caller map is in `tests/routers/test_barrido_permisos.py`."""

from app.api.endpoints._permisos_productos import PERMISO_ADMIN_PANEL  # noqa: F401 - the /admin tabs, same gate

# ERP / ML / catalog syncs run by hand; no screen calls them.
PERMISO_SINCRONIZAR = "admin.sincronizar"
# /dashboard-ventas-fuera, its Rentabilidad tab and its excluded sellers. It comes on top of the seller scope
# (`alcance_sm`), which only says whose sales are shown.
PERMISO_VENTAS_FUERA = "ventas_fuera.ver_dashboard"
# /mla-banlist (its MLA and product tabs).
PERMISO_BANLIST = "admin.gestionar_mla_banlist"
# /items-sin-mla.
PERMISO_ITEMS_SIN_MLA = "admin.ver_items_sin_mla"
# /notificaciones (a price-change notice reads the stored price).
PERMISO_NOTIFICACIONES_PRECIO = "reportes.ver_notificaciones"
# /productos and /precios-listas.
PERMISO_PRODUCTOS = "productos.ver"
# /tienda.
PERMISO_TIENDA = "productos.ver_tienda"
# The product list: Productos, Publicaciones ML's prices, the product pickers of /sell-in (bonus, sell-out campaigns,
# groups) and the pre-assembly search of /pedidos-preparacion.
PERMISOS_LISTA_PRODUCTOS = [PERMISO_PRODUCTOS, "ml_ops.ver", "sell_in.ver", "ordenes.ver_preparacion"]
# The brands / subcategories of the chosen PMs: the PM filter of Productos and Tienda.
PERMISOS_FILTRO_PM = [PERMISO_PRODUCTOS, PERMISO_TIENDA]
# The PM list (names and emails): the PM filters of Productos, Tienda, Publicaciones ML and Métricas ML, and
# /gestion-pm. A brand's titular also reads it in /mis-sub-pms, which has no permission of its own.
PERMISOS_LISTA_PMS = [
    *PERMISOS_FILTRO_PM,
    "ml_ops.ver",
    "ml_metricas.ver",
    "ventas_ml.ver_dashboard",
    "ventas_fuera.ver_metricas_pdf",
    "ml_publicaciones.ver_auditoria_stock",
    "admin.gestionar_pms",
]
# The operator PIN: the lock of /pedidos-preparacion and /seriar-productos, and the depósito scan of /control-deposito.
PERMISOS_PIN_OPERADOR = ["ordenes.ver_preparacion", "rma.control_deposito", "deposito.load_serials"]
