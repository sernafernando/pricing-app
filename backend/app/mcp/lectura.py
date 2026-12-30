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

import copy
import dataclasses
import re
import unicodedata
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
CODIGO = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")


@dataclass(frozen=True)
class Entrada:
    path: str
    modulo: str
    descripcion: str
    # The permission(s) that open this endpoint's screen or tab in the app: any of them.
    permiso_ui: tuple[str, ...]
    strip_costs: bool = False
    # Also needed, ALL of them: for a screen behind two gates (a panel inside a page, a tab inside a route).
    requiere: tuple[str, ...] = ()
    # Query values always sent and not changeable (e.g. lite=true so the endpoint makes no live external call).
    fijos: tuple[tuple[str, Any], ...] = ()

    # Explicit exception for screens gated only by the authenticated MCP session.
    solo_login: bool = False
    # The permission that shows this screen's costs (strip_costs drops them without it): the web's own gate.
    permiso_costos: str = PERMISO_VER_COSTOS
    # Keys never sent to the assistant, at any depth (e.g. staff names inside a customer listing).
    drop_keys: tuple[str, ...] = ()
    # The endpoint has no limit/page_size: the MCP pages it (tools.ToolSpec.slice_rows).
    slice_rows: str | None = None

    def abre(self, permisos: frozenset[str]) -> bool:
        tiene_acceso = self.solo_login if not self.permiso_ui else bool(set(self.permiso_ui) & permisos)
        return tiene_acceso and set(self.requiere) <= permisos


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
    "compras_pedidos": _compras(
        f"{_C}/pedidos",
        "Lists purchase orders (pedidos de compra, órdenes de compra, OC), paginated, with balances and FX. "
        "For órdenes de compra pendientes, por recibir o sin recibir (Depósito → Por recibir), pass "
        "tipo=mercaderia and estado=pagado,en_cuenta_corriente. Pending receipt is not pending payment.",
        _PEDIDOS,
    ),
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
    "padron_arca": _compras(
        "/api/administracion/padron-arca", "Switch and progress of the ARCA tax registry refresh", _PROVEEDORES
    ),
    "padron_arca_revisiones": _compras(
        "/api/administracion/padron-arca/revisiones",
        "Customers and suppliers whose stored IVA condition differs from ARCA's",
        _PROVEEDORES,
    ),
}


# Productos y precios (handoffs/mcp-pricing-inventario.md Appendix A; screen permissions from App.jsx and tabs).
LECTURA.update(
    {
        "productos_calculos": Entrada(
            "/api/calculos", "Productos y precios", "Listar Calculos", ("reportes.ver_calculadora",), strip_costs=True
        ),
        "productos_calculos_item": Entrada(
            "/api/calculos/{calculo_id}",
            "Productos y precios",
            "Obtener Calculo",
            ("reportes.ver_calculadora",),
            strip_costs=True,
        ),
        "productos_config_operaciones_actividad": Entrada(
            "/api/config-operaciones/actividad",
            "Productos y precios",
            "Listar actividad de operadores",
            ("envios_flex.config",),
        ),
        "productos_config_operaciones_costos": Entrada(
            "/api/config-operaciones/costos",
            "Productos y precios",
            "Listar costos vigentes por logística × cordón",
            ("envios_flex.config",),
        ),
        "productos_config_operaciones_costos_historial": Entrada(
            "/api/config-operaciones/costos/historial",
            "Productos y precios",
            "Historial de costos de envío",
            ("envios_flex.config",),
        ),
        "productos_config_operaciones_lluvia_offset": Entrada(
            "/api/config-operaciones/lluvia-offset",
            "Productos y precios",
            "Obtener configuración de offset por lluvia",
            ("envios_flex.config",),
        ),
        "productos_config_operaciones_operadores": Entrada(
            "/api/config-operaciones/operadores", "Productos y precios", "Listar operadores", ("envios_flex.config",)
        ),
        "productos_config_operaciones_precios_envio": Entrada(
            "/api/config-operaciones/precios-envio",
            "Productos y precios",
            "Lo que se cobra por un envío, por zona y tamaño",
            ("envios_flex.config",),
        ),
        "productos_config_operaciones_tamanos_bulto": Entrada(
            "/api/config-operaciones/tamanos-bulto",
            "Productos y precios",
            "Cortes de tamaño de bulto de Etiquetas ML",
            ("envios_flex.config",),
        ),
        "productos_config_operaciones_tabs": Entrada(
            "/api/config-operaciones/tabs", "Productos y precios", "Listar config de tabs", ("envios_flex.config",)
        ),
        "productos_impuestos_venta": Entrada(
            "/api/impuestos-venta", "Productos y precios", "Listar Impuestos Venta", ("ml_ops.ver",)
        ),
        "productos_varios_venta_pct": Entrada(
            "/api/varios-venta-pct", "Productos y precios", "Listar Varios Venta Pct", ("ml_ops.ver",)
        ),
        "productos_varios_venta_pct_actual": Entrada(
            "/api/varios-venta-pct/actual", "Productos y precios", "Obtener Varios Venta Pct Actual", ("ml_ops.ver",)
        ),
        "productos_pricing_constants": Entrada(
            "/api/pricing-constants", "Productos y precios", "Listar Pricing Constants", ("admin.ver_panel",)
        ),
        "productos_pricing_constants_actual": Entrada(
            "/api/pricing-constants/actual",
            "Productos y precios",
            "Obtener Pricing Constants Actual",
            ("admin.ver_panel", "ventas_fuera.ver_dashboard", "ventas_fuera.ver_metricas_pdf"),
        ),
        "productos_items_sin_mla_anomalias_vinculadas": Entrada(
            "/api/items-sin-mla/anomalias-vinculadas",
            "Productos y precios",
            "Get Anomalias Vinculadas",
            ("admin.ver_anomalias_vinculadas",),
        ),
        "productos_items_sin_mla_comparacion_baneados": Entrada(
            "/api/items-sin-mla/comparacion-baneados",
            "Productos y precios",
            "Get Comparacion Baneados",
            ("admin.gestionar_comparacion_banlist",),
        ),
        "productos_items_sin_mla_comparacion_listas": Entrada(
            "/api/items-sin-mla/comparacion-listas",
            "Productos y precios",
            "Get Comparacion Listas",
            ("admin.ver_comparacion_listas_ml",),
        ),
        "productos_items_sin_mla_items_baneados": Entrada(
            "/api/items-sin-mla/items-baneados",
            "Productos y precios",
            "Get Items Baneados",
            ("admin.gestionar_items_sin_mla_banlist",),
        ),
        "productos_items_sin_mla_items_sin_mla": Entrada(
            "/api/items-sin-mla/items-sin-mla", "Productos y precios", "Get Items Sin Mla", ("admin.ver_items_sin_mla",)
        ),
        "productos_items_sin_mla_listas_precios": Entrada(
            "/api/items-sin-mla/listas-precios",
            "Productos y precios",
            "Get Listas Precios",
            ("admin.ver_items_sin_mla",),
        ),
        "productos_items_sin_mla_marcas": Entrada(
            "/api/items-sin-mla/marcas", "Productos y precios", "Get Marcas Sin Mla", ("admin.ver_items_sin_mla",)
        ),
        "productos_items_sin_mla_tiendas_oficiales": Entrada(
            "/api/items-sin-mla/tiendas-oficiales",
            "Productos y precios",
            "Get Tiendas Oficiales",
            ("admin.ver_items_sin_mla",),
        ),
        "productos_marcas_pm": Entrada(
            "/api/marcas-pm", "Productos y precios", "Listar Marcas Pm", ("admin.gestionar_pms",)
        ),
        "productos_marcas_pm_categorias_disponibles": Entrada(
            "/api/marcas-pm/categorias-disponibles",
            "Productos y precios",
            "Categorias Disponibles Por Marca",
            ("admin.gestionar_pms",),
        ),
        "productos_pms_marcas": Entrada(
            "/api/pms/marcas",
            "Productos y precios",
            "Obtener Marcas Por Pms",
            ("productos.ver", "productos.ver_tienda"),
        ),
        "productos_pms_subcategorias": Entrada(
            "/api/pms/subcategorias",
            "Productos y precios",
            "Obtener Subcategorias Por Pms",
            ("productos.ver", "productos.ver_tienda"),
        ),
        "productos_markups_tienda_brands": Entrada(
            "/api/markups-tienda/brands",
            "Productos y precios",
            "Listar Brands Con Markups",
            ("productos.gestionar_markups_tienda",),
        ),
        "productos_markups_tienda_config": Entrada(
            "/api/markups-tienda/config",
            "Productos y precios",
            "Obtener Config Tienda",
            ("productos.gestionar_markups_tienda",),
        ),
        "productos_markups_tienda_config_item": Entrada(
            "/api/markups-tienda/config/{clave}",
            "Productos y precios",
            "Obtener Config Valor",
            ("productos.gestionar_markups_tienda",),
        ),
        "productos_markups_tienda_productos": Entrada(
            "/api/markups-tienda/productos",
            "Productos y precios",
            "Listar Productos Con Markup",
            ("productos.gestionar_markups_tienda",),
        ),
        "productos_markups_tienda_stats": Entrada(
            "/api/markups-tienda/stats",
            "Productos y precios",
            "Obtener Estadisticas Markups",
            ("productos.gestionar_markups_tienda",),
        ),
        "productos_mla_banlist": Entrada(
            "/api/mla-banlist", "Productos y precios", "Listar Banlist", ("admin.gestionar_mla_banlist",)
        ),
        "productos_mla_banlist_check": Entrada(
            "/api/mla-banlist/check/{mla}",
            "Productos y precios",
            "Verificar Mla Baneado",
            ("admin.gestionar_mla_banlist",),
        ),
        "producto_banlist": Entrada(
            "/api/producto-banlist", "Productos y precios", "Listar Banlist", ("admin.gestionar_mla_banlist",)
        ),
        "productos_buscar_productos_erp": Entrada(
            "/api/buscar-productos-erp",
            "Productos y precios",
            "Buscar Productos Erp",
            ("productos.gestionar_markups_tienda", "ventas_fuera.ver_dashboard", "ventas_fuera.ver_metricas_pdf"),
            strip_costs=True,
        ),
        "productos_tipo_cambio_hoy": Entrada(
            "/api/tipo-cambio-hoy", "Productos y precios", "Obtener Tipo Cambio", ("productos.ver",)
        ),
        "productos_precios_calcular_markup": Entrada(
            "/api/precios/calcular-markup",
            "Productos y precios",
            "Calcular Markup Get",
            ("productos.ver", "ml_ops.ver"),
            strip_costs=True,
        ),
        "productos_produccion_banlist": Entrada(
            "/api/produccion-banlist", "Productos y precios", "Obtener Banlist", ("ordenes.ver_preparacion",)
        ),
        "productos_produccion_prearmado": Entrada(
            "/api/produccion-prearmado", "Productos y precios", "Obtener Prearmados", ("ordenes.ver_preparacion",)
        ),
        "productos": Entrada(
            "/api/productos",
            "Productos y precios",
            "Listar Productos",
            ("productos.ver", "ml_ops.ver"),
            strip_costs=True,
        ),
        "productos_tienda": Entrada(
            "/api/productos/tienda",
            "Productos y precios",
            "Listar Productos Tienda",
            ("productos.ver_tienda",),
            strip_costs=True,
        ),
        "productos_item": Entrada(
            "/api/productos/{item_id}", "Productos y precios", "Obtener Producto", ("productos.ver",), strip_costs=True
        ),
        "productos_pricing_stored": Entrada(
            "/api/productos/{item_id}/pricing-stored",
            "Productos y precios",
            "Obtener Precio Stored",
            ("reportes.ver_notificaciones",),
            strip_costs=True,
        ),
        "productos_ofertas_vigentes": Entrada(
            "/api/productos/{item_id}/ofertas-vigentes",
            "Productos y precios",
            "Obtener Ofertas Vigentes",
            ("productos.ver",),
        ),
        "productos_mercadolibre": Entrada(
            "/api/productos/{item_id}/mercadolibre",
            "Productos y precios",
            "Obtener Datos Ml Producto",
            ("productos.ver", "ml_ops.ver"),
            fijos=(("lite", True),),
        ),
        "productos_mercadolibre_tree": Entrada(
            "/api/productos/{item_id}/mercadolibre/tree",
            "Productos y precios",
            "Obtener Arbol Ml Producto",
            ("productos.ver", "ml_ops.ver"),
        ),
        "productos_costo_si_override": Entrada(
            "/api/productos/{item_id}/costo-si-override",
            "Productos y precios",
            "Leer",
            ("productos.ver",),
            strip_costs=True,
        ),
        "productos_categorias": Entrada(
            "/api/categorias",
            "Productos y precios",
            "Listar Categorias",
            ("productos.ver", "ml_ops.ver", "productos.ver_tienda"),
        ),
        "productos_marcas": Entrada(
            "/api/marcas",
            "Productos y precios",
            "Listar Marcas",
            ("productos.ver", "ml_ops.ver", "productos.ver_tienda"),
        ),
        "productos_subcategorias": Entrada(
            "/api/subcategorias",
            "Productos y precios",
            "Listar Subcategorias",
            ("productos.ver", "ml_ops.ver", "productos.ver_tienda"),
        ),
        "productos_stats": Entrada("/api/stats", "Productos y precios", "Obtener Estadisticas", ("admin.sincronizar",)),
        "productos_stats_dinamicos": Entrada(
            "/api/stats-dinamicos",
            "Productos y precios",
            "Obtener Stats Dinamicos",
            ("productos.ver", "productos.ver_tienda"),
        ),
        "productos_marcas_visibles": Entrada(
            # Admin page (admin.ver_panel, App.jsx:144) > Marcas visibles panel (backend admin.marcas_visibles).
            "/api/marcas-visibles",
            "Productos y precios",
            "Listar Marcas Visibles",
            ("admin.marcas_visibles",),
            requiere=("admin.ver_panel",),
        ),
        "productos_tiendas_oficiales": Entrada(
            "/api/tiendas-oficiales",
            "Productos y precios",
            "Listar Tiendas Oficiales",
            ("admin.ver_panel", "productos.ver", "ml_ops.ver"),
        ),
        "productos_ml_item_overrides": Entrada(
            "/api/ml-item-overrides/{item_id}", "Productos y precios", "Get Override", ("productos.ver", "ml_ops.ver")
        ),
        # Notebooks / PCs views of Tienda: specs and item-base groups, no prices nor costs.
        "catalogo_equipos": Entrada(
            "/api/catalogo-equipos", "Productos y precios", "Listar Notebooks y PCs", ("productos.ver_tienda",)
        ),
        "producto_categorias": Entrada("/api/producto-categorias", "Productos y precios", "Listar", ("productos.ver",)),
        "producto_categorias_tn_categorias": Entrada(
            "/api/producto-categorias/tn-categorias", "Productos y precios", "Listar Tn", ("productos.ver",)
        ),
        "producto_imagenes": Entrada(
            "/api/producto-imagenes/{item_id}", "Productos y precios", "Leer", ("productos.ver",)
        ),
        "producto_marcas": Entrada("/api/producto-marcas", "Productos y precios", "Listar", ("productos.ver",)),
        "producto_specs": Entrada("/api/producto-specs", "Productos y precios", "Listar", ("productos.ver",)),
        "producto_specs_campos": Entrada(
            "/api/producto-specs/campos", "Productos y precios", "Listar Campos", ("productos.ver",)
        ),
        "producto_specs_herencia": Entrada(
            "/api/producto-specs/{item_id}/herencia", "Productos y precios", "Previa Herencia", ("productos.ver",)
        ),
        "producto_specs_herencia_historial": Entrada(
            "/api/producto-specs/{item_id}/herencia/historial",
            "Productos y precios",
            "Historial Herencia",
            ("productos.ver",),
        ),
        "producto_specs_item": Entrada(
            "/api/producto-specs/{item_id}", "Productos y precios", "Leer", ("productos.ver",)
        ),
        "producto_specs_marcas": Entrada(
            "/api/producto-specs/marcas", "Productos y precios", "Listar Marcas", ("productos.ver",)
        ),
        "producto_specs_valores": Entrada(
            "/api/producto-specs/valores/{campo}", "Productos y precios", "Listar Valores", ("productos.ver",)
        ),
        "producto_tn_vinculos": Entrada(
            "/api/producto-tn-vinculos/{item_id}", "Productos y precios", "Leer", ("productos.ver",)
        ),
        "producto_tn_vinculos_candidatos": Entrada(
            "/api/producto-tn-vinculos/{item_id}/candidatos", "Productos y precios", "Candidatos", ("productos.ver",)
        ),
        "productos_propios_maestro": Entrada(
            "/api/productos-propios/maestro", "Productos y precios", "Listar Maestro", ("productos.ver",)
        ),
        "productos_propios_maestro_item": Entrada(
            "/api/productos-propios/{item_id}/maestro", "Productos y precios", "Get Maestro", ("productos.ver",)
        ),
        "productos_propios": Entrada(
            "/api/productos-propios/{item_id}",
            "Productos y precios",
            "Get Producto Propio",
            ("productos.ver", "ml_ops.ver"),
        ),
    }
)


# Ventas / Métricas (Appendix A). Ventas por fuera ML, Tienda Nube and their rentabilidad tabs: see "Sell in / sell
# out" below (their endpoints mask cost/ganancia by permission themselves since 2026-12-04).
# The TN tab of /items-sin-mla: page gate + tab gate (App.jsx:170, ItemsSinMLA.jsx:2225).
_TN_TAB = ("admin.ver_items_sin_mla", "admin.ver_tn_reconciliacion")
LECTURA.update(
    {
        "dashboard_tplink_metricas_generales": Entrada(
            "/api/dashboard-tplink/metricas-generales",
            "Ventas y métricas",
            "Get Metricas Generales Tplink",
            ("dashboard_tplink.ver",),
            strip_costs=True,
        ),
        "dashboard_tplink_operaciones": Entrada(
            "/api/dashboard-tplink/operaciones",
            "Ventas y métricas",
            "Get Operaciones Tplink",
            ("dashboard_tplink.ver",),
            strip_costs=True,
        ),
        "dashboard_tplink_por_categoria": Entrada(
            "/api/dashboard-tplink/por-categoria",
            "Ventas y métricas",
            "Get Ventas Por Categoria Tplink",
            ("dashboard_tplink.ver",),
            strip_costs=True,
        ),
        "dashboard_tplink_por_dia": Entrada(
            "/api/dashboard-tplink/por-dia",
            "Ventas y métricas",
            "Get Ventas Por Dia Tplink",
            ("dashboard_tplink.ver",),
            strip_costs=True,
        ),
        "dashboard_tplink_stock": Entrada(
            "/api/dashboard-tplink/stock",
            "Ventas y métricas",
            "Get Stock Tplink",
            ("dashboard_tplink.ver",),
            strip_costs=True,
        ),
        "dashboard_tplink_top_productos": Entrada(
            "/api/dashboard-tplink/top-productos",
            "Ventas y métricas",
            "Get Top Productos Tplink",
            ("dashboard_tplink.ver",),
            strip_costs=True,
        ),
        "dashboard_tplink_categorias_disponibles": Entrada(
            "/api/dashboard-tplink/categorias-disponibles",
            "Ventas y métricas",
            "Get Categorias Disponibles Tplink",
            ("dashboard_tplink.ver",),
        ),
        "dashboard_tplink_por_logistica": Entrada(
            "/api/dashboard-tplink/por-logistica",
            "Ventas y métricas",
            "Get Ventas Por Logistica Tplink",
            ("dashboard_tplink.ver",),
        ),
        "ventas_fuera_pdf_alcances": Entrada(
            "/api/ventas-fuera-pdf/alcances",
            "Ventas y métricas",
            "Alcances",
            ("ventas_fuera.subir_pdf", "ventas_fuera.ver_metricas_pdf"),
        ),
        "ventas_fuera_pdf_sin_producto_resumen": Entrada(
            "/api/ventas-fuera-pdf/sin-producto/resumen",
            "Ventas y métricas",
            "Resumen Sin Producto",
            ("ventas_fuera.ver_metricas_pdf",),
        ),
        # backend: body admin.gestionar_tn_reconcile_banlist. screen: /items-sin-mla (admin.ver_items_sin_mla,
        # App.jsx:170) > TN tab (admin.ver_tn_reconciliacion, ItemsSinMLA.jsx:2225) > banlist (TiendaNubeReconcile.jsx:94).
        "tienda_nube_reconcile_baneados": Entrada(
            "/api/tienda-nube-reconcile/baneados",
            "Ventas y métricas",
            "Get Banlist",
            ("admin.gestionar_tn_reconcile_banlist",),
            requiere=_TN_TAB,
        ),
        # backend: body admin.gestionar_tn_publicacion. screen: the same TN tab > publish modal (useCategoryPicker.js:140).
        "tienda_nube_reconcile_categorias": Entrada(
            "/api/tienda-nube-reconcile/categorias",
            "Ventas y métricas",
            "Buscar Categorias",
            ("admin.gestionar_tn_publicacion",),
            requiere=_TN_TAB,
        ),
        # backend: body admin.gestionar_tn_publicacion. screen: the same TN tab > publish modal (usePublishPricing.js).
        "tienda_nube_reconcile_precio_tn": Entrada(
            "/api/tienda-nube-reconcile/precio-tn",
            "Ventas y métricas",
            "Obtener Precio Tn",
            ("admin.gestionar_tn_publicacion",),
            requiere=_TN_TAB,
        ),
        # backend: login only. screen: /perfiles-medidas (admin.gestionar_tn_perfiles, App.jsx:210). The TN publish
        # modal also reads it, but behind the TN tab's two gates; the route gate alone is the simpler stricter choice.
        "tn_measurement_profiles": Entrada(
            "/api/tn-measurement-profiles", "Ventas y métricas", "Listar Perfiles", ("admin.gestionar_tn_perfiles",)
        ),
    }
)


# Logística (Appendix A). The listings with recipients are read since slice C2 (below, owner opt-in 7.2); the Envíos
# Flex listing's shipping cost is masked only in the UI (envios_flex.config), so its entry strips it on that permission.
# Each entry: "backend:" is the endpoint's own gate (§4.4, read in the code), "screen:" the route/tab gate in the UI.
# Tabs inside the /pedidos-preparacion route (App.jsx:173, ordenes.ver_preparacion) require that code too.
_PREPARACION = ("ordenes.ver_preparacion",)
LECTURA.update(
    {
        # backend: body admin.ver_items_sin_mla. screen: /items-sin-mla (App.jsx:170).
        "logistica_asignaciones_items_sin_mla": Entrada(
            "/api/asignaciones/items-sin-mla",
            "Logística",
            "Get Asignaciones Items Sin Mla",
            ("admin.ver_items_sin_mla",),
        ),
        # backend: body admin.asignar_items_sin_mla | admin.gestionar_asignaciones (asignaciones.py:563-567).
        # screen: /items-sin-mla (admin.ver_items_sin_mla) > assign controls (ItemsSinMLA.jsx:212,1408).
        "logistica_asignaciones_usuarios_asignables": Entrada(
            "/api/asignaciones/usuarios-asignables",
            "Logística",
            "Get Usuarios Asignables",
            ("admin.asignar_items_sin_mla", "admin.gestionar_asignaciones"),
            requiere=("admin.ver_items_sin_mla",),
        ),
        # backend: body envios_flex.ver. screen: /pedidos-preparacion > Checkeo colecta tab (TabCheckeoColecta.jsx).
        "logistica_colectas": Entrada(
            "/api/colectas", "Logística", "Listar colectas", ("envios_flex.ver",), requiere=_PREPARACION
        ),
        # backend: body preparacion.etiquetas_ml. screen: /pedidos-preparacion > Etiquetas ML tab (TabEtiquetasML.jsx).
        "logistica_preparacion_etiquetas_ml": Entrada(
            "/api/preparacion/etiquetas-ml",
            "Logística",
            "Envíos ML con etiqueta para imprimir, por tamaño de bulto y producto",
            ("preparacion.etiquetas_ml",),
            requiere=_PREPARACION,
        ),
        "logistica_preparacion_etiquetas_ml_proximo_dia": Entrada(
            "/api/preparacion/etiquetas-ml/proximo-dia",
            "Logística",
            "Próximo día de despacho con etiquetas ML y cuántas hay",
            ("preparacion.etiquetas_ml",),
            requiere=_PREPARACION,
        ),
        "logistica_colectas_siguiente_numero": Entrada(
            "/api/colectas/siguiente-numero",
            "Logística",
            "Siguiente número de colecta para una fecha",
            ("envios_flex.ver",),
            requiere=_PREPARACION,
        ),
        # backend: login only. screen: Productos (productos.ver, App.jsx:133) / Publicaciones ML (ml_ops.ver, :188).
        "logistica_equipos": Entrada("/api/equipos", "Logística", "Listar Equipos", ("productos.ver", "ml_ops.ver")),
        "logistica_equipos_usuarios_disponibles": Entrada(
            "/api/equipos/usuarios-disponibles",
            "Logística",
            "Listar Usuarios Disponibles",
            ("productos.ver", "ml_ops.ver"),
        ),
        "logistica_equipos_miembros": Entrada(
            "/api/equipos/{equipo_id}/miembros", "Logística", "Listar Miembros", ("productos.ver", "ml_ops.ver")
        ),
        # backend: gestion_full.ver. screen: /gestion-full (App.jsx:161), Envíos tab ungated (GestionFull.jsx:367).
        "logistica_gestion_full": Entrada("/api/gestion-full", "Logística", "Get Gestion Full", ("gestion_full.ver",)),
        "logistica_gestion_full_envios": Entrada(
            "/api/gestion-full/envios", "Logística", "Get Envios", ("gestion_full.ver",)
        ),
        "logistica_gestion_full_envios_item": Entrada(
            "/api/gestion-full/envios/{inbound_id}", "Logística", "Get Envio Detail", ("gestion_full.ver",)
        ),
        # backend: gestion_full.ver. screen: /gestion-full > Gestor tab (gestion_full.gestor, GestionFull.jsx:343).
        "logistica_gestion_full_package": Entrada(
            "/api/gestion-full/package",
            "Logística",
            "Get Package",
            ("gestion_full.gestor",),
            requiere=("gestion_full.ver",),
        ),
        # backend: gestion_full.depositos (gestion_full.py:891). screen: /gestion-full > Depósitos tab (GestionFull.jsx:332).
        "logistica_gestion_full_unidades_caja_pendientes": Entrada(
            "/api/gestion-full/unidades-caja/pendientes",
            "Logística",
            "Get Unidades Caja Pendientes",
            ("gestion_full.depositos",),
            requiere=("gestion_full.ver",),
        ),
        # backend: login only. screen: /pedidos-preparacion tabs (Envíos Flex, Pistoleado, Pedidos pendientes) and
        # Config operaciones (envios_flex.config). The route gate is required: the config screen lists them too, but
        # the stricter reading wins (never weaker than any screen).
        "logistica_logisticas": Entrada(
            "/api/logisticas",
            "Logística",
            "Listar logísticas",
            ("envios_flex.ver", "envios_flex.pistoleado", "pedidos.ver_pendientes", "envios_flex.config"),
            requiere=_PREPARACION,
        ),
        "logistica_transportes": Entrada(
            "/api/transportes",
            "Logística",
            "Listar transportes",
            ("envios_flex.ver", "pedidos.ver_pendientes", "envios_flex.config"),
            requiere=_PREPARACION,
        ),
        # backend: login only; vista_produccion defaults to False (pedidos_preparacion.py:95) = the whole preparation
        # list. screen: /pedidos-preparacion (ordenes.ver_preparacion) or /produccion (produccion.ver_combos, :174).
        "logistica_pedidos_preparacion_resumen": Entrada(
            "/api/pedidos-preparacion/resumen",
            "Logística",
            "Obtener Resumen",
            ("produccion.ver_combos",),
            requiere=_PREPARACION,
        ),
        # backend: login only. screen: /produccion (produccion.ver_combos, Produccion.jsx:40,53).
        "logistica_pedidos_preparacion_tipos_envio": Entrada(
            "/api/pedidos-preparacion/tipos-envio", "Logística", "Obtener Tipos Envio", ("produccion.ver_combos",)
        ),
        "logistica_pedidos_preparacion_componentes_item": Entrada(
            "/api/pedidos-preparacion/componentes/{item_id}",
            "Logística",
            "Obtener Componentes",
            ("produccion.ver_combos",),
        ),
        # backend: produccion.prearmar_combos. screen: /prearmado (App.jsx:175).
        "logistica_prearmado": Entrada(
            "/api/prearmado", "Logística", "Listar Prearmados", ("produccion.prearmar_combos",)
        ),
        "logistica_prearmado_combos_search": Entrada(
            "/api/prearmado/combos/search", "Logística", "Buscar Combos", ("produccion.prearmar_combos",)
        ),
        "logistica_prearmado_componentes_item": Entrada(
            "/api/prearmado/componentes/{combo_item_id}",
            "Logística",
            "Obtener Componentes Para Prearmado",
            ("produccion.prearmar_combos",),
        ),
        "logistica_prearmado_item": Entrada(
            "/api/prearmado/{prearmado_id}", "Logística", "Obtener Prearmado", ("produccion.prearmar_combos",)
        ),
        # backend: produccion.ver_prearmadas_stats. screen: /prearmadas-stats (App.jsx:176).
        "logistica_prearmados_stats_armadas": Entrada(
            "/api/prearmados/stats/armadas", "Logística", "Stats Armadas", ("produccion.ver_prearmadas_stats",)
        ),
        # backend: body ordenes.gestionar_turbo_routing. screen: /turbo-routing (App.jsx:179).
        "logistica_turbo_banlist": Entrada(
            "/api/turbo/banlist", "Logística", "Listar Envios Baneados", ("ordenes.gestionar_turbo_routing",)
        ),
        "logistica_turbo_estadisticas": Entrada(
            "/api/turbo/estadisticas", "Logística", "Obtener Estadisticas", ("ordenes.gestionar_turbo_routing",)
        ),
        "logistica_turbo_zonas": Entrada(
            "/api/turbo/zonas", "Logística", "Obtener Zonas", ("ordenes.gestionar_turbo_routing",)
        ),
    }
)

# Logística, slice B (odd/tasks/mcp-lectura-resto.md T2) and C2 (T3b, the listings with recipients). The files, the
# live calls and the staff activity are in tools.EXCLUDED_ROUTES. A GET no screen reads takes its module's screen (A1).
_CP = ("envios_flex.ver_codigos_postales",)
_FLEX = ("envios_flex.ver",)
_EXPORT = ("pedidos.ver_pendientes",)
# Read by a /pedidos-preparacion tab (envios_flex.ver) and by /seguimiento-envios (seguimiento_envios.ver, App.jsx:221);
# the backend asks envios_flex.ver in both.
_PREP_O_SEGUIMIENTO = ("ordenes.ver_preparacion", "seguimiento_envios.ver")
LECTURA.update(
    {
        # backend: login only. screen: /pedidos-preparacion > Códigos postales tab (PedidosPreparacion.jsx:145-149).
        "logistica_codigos_postales": Entrada(
            "/api/codigos-postales",
            "Logística",
            "Postal codes with locality and shipment count",
            _CP,
            requiere=_PREPARACION,
        ),
        "logistica_codigos_postales_estadisticas": Entrada(
            "/api/codigos-postales/estadisticas", "Logística", "Postal code totals", _CP, requiere=_PREPARACION
        ),
        "logistica_zonas": Entrada(
            "/api/logisticas-zonas", "Logística", "Postal codes each logistics does not do", _CP, requiere=_PREPARACION
        ),
        "logistica_zonas_historial": Entrada(
            "/api/logisticas-zonas/historial",
            "Logística",
            "Who turned a logistics' zones on or off",
            _CP,
            requiere=_PREPARACION,
        ),
        # backend: body envios_flex.ver. screen: Checkeo colecta tab; no screen reads the totals (A1: same tab).
        "logistica_etiquetas_colecta_estadisticas": Entrada(
            "/api/etiquetas-colecta/estadisticas", "Logística", "Colecta label totals", _FLEX, requiere=_PREPARACION
        ),
        "logistica_etiquetas_colecta_lotes": Entrada(
            "/api/etiquetas-colecta/lotes", "Logística", "Colecta label batches", _FLEX, requiere=_PREPARACION
        ),
        # backend: body envios_flex.ver. screen: Checkeo colecta tab and Seguimiento de envíos (CheckColectaReadonly).
        "logistica_etiquetas_colecta_estadisticas_por_dia": Entrada(
            "/api/etiquetas-colecta/estadisticas-por-dia",
            "Logística",
            "Colecta labels per day",
            _PREP_O_SEGUIMIENTO,
            requiere=_FLEX,
        ),
        "logistica_etiquetas_colecta_items": Entrada(
            "/api/etiquetas-colecta/{shipping_id}/items",
            "Logística",
            "Items of one colecta shipment",
            _PREP_O_SEGUIMIENTO,
            requiere=_FLEX,
        ),
        # backend: body envios_flex.ver. screen: Envíos Flex tab and Seguimiento de envíos (EnviosVistaFlag).
        "logistica_etiquetas_envio_check_updates": Entrada(
            "/api/etiquetas-envio/check-updates",
            "Logística",
            "How many Envíos Flex labels and when last updated",
            _PREP_O_SEGUIMIENTO,
            requiere=_FLEX,
        ),
        # backend: body envios_flex.ver. screen: Envíos Flex tab (calendar, batches, items of a shipment).
        "logistica_etiquetas_envio_estadisticas_por_dia": Entrada(
            "/api/etiquetas-envio/estadisticas-por-dia",
            "Logística",
            "Envíos Flex labels per day",
            _FLEX,
            requiere=_PREPARACION,
        ),
        "logistica_etiquetas_envio_lotes": Entrada(
            "/api/etiquetas-envio/lotes", "Logística", "Envíos Flex label batches", _FLEX, requiere=_PREPARACION
        ),
        "logistica_etiquetas_envio_items": Entrada(
            "/api/etiquetas-envio/{shipping_id}/items",
            "Logística",
            "Items of one Envíos Flex shipment",
            _FLEX,
            requiere=_PREPARACION,
        ),
        # backend: seguimiento_envios.ver. screen: Seguimiento de envíos > Canceladas en viaje tab.
        "logistica_canceladas_en_viaje": Entrada(
            "/api/cancelled-in-transit",
            "Logística",
            "Cancelled parcels the messenger has to bring back: waiting, returned or lost, with their serials",
            ("seguimiento_envios.ver",),
            # Who scanned or marked it is staff data, not in the opt-in.
            drop_keys=("scanned_by", "by"),
        ),
        # backend: login only. screen: Pedidos pendientes (export) tab; the pedidos-simple filters have no screen (A1).
        "logistica_pedidos_local_estadisticas": Entrada(
            "/api/pedidos-local/estadisticas", "Logística", "Local order totals", _EXPORT, requiere=_PREPARACION
        ),
        "logistica_pedidos_local_provincias": Entrada(
            "/api/pedidos-local/provincias-disponibles",
            "Logística",
            "Provinces with local orders (filter)",
            _EXPORT,
            requiere=_PREPARACION,
        ),
        "logistica_pedidos_local_vendedores": Entrada(
            "/api/pedidos-local/usuarios-disponibles",
            "Logística",
            "ERP sellers with local orders (filter)",
            _EXPORT,
            requiere=_PREPARACION,
        ),
        "logistica_pedidos_simple_estadisticas": Entrada(
            "/api/pedidos-simple/estadisticas", "Logística", "Pending order totals", _EXPORT, requiere=_PREPARACION
        ),
        "logistica_pedidos_simple_provincias": Entrada(
            "/api/pedidos-simple/provincias-disponibles",
            "Logística",
            "Provinces with pending orders (filter)",
            _EXPORT,
            requiere=_PREPARACION,
        ),
        "logistica_pedidos_simple_vendedores": Entrada(
            "/api/pedidos-simple/usuarios-disponibles",
            "Logística",
            "ERP sellers with pending orders (filter)",
            _EXPORT,
            requiere=_PREPARACION,
        ),
        # backend: alertas.ver_free_shipping (free_shipping_alerts.py:212-225). screen: /free-shipping-alerts
        # (App.jsx:219) and the top bar badge.
        "alertas_free_shipping": Entrada(
            "/api/free-shipping-alerts", "Alertas", "Free shipping alerts", ("alertas.ver_free_shipping",)
        ),
        # Slice C2, the listings with recipients (owner opt-in, inventario 7.2: "Sí, igual que en la web").
        # backend: body envios_flex.ver. screen: Checkeo colecta / Envíos Flex tabs and Seguimiento de envíos.
        "logistica_etiquetas_colecta": Entrada(
            "/api/etiquetas-colecta",
            "Logística",
            "Colecta labels with their recipients",
            _PREP_O_SEGUIMIENTO,
            requiere=_FLEX,
            slice_rows="",  # no limit/page_size on the endpoint
        ),
        # The web shows the shipping cost (costo_envio, costo_override) only with envios_flex.config
        # (TabEnviosFlex.jsx:118); the backend sends it to every envios_flex.ver holder.
        "logistica_etiquetas_envio": Entrada(
            "/api/etiquetas-envio",
            "Logística",
            "Envíos Flex shipments with their recipients",
            _PREP_O_SEGUIMIENTO,
            requiere=_FLEX,
            strip_costs=True,
            permiso_costos="envios_flex.config",
            # Who scanned, flagged, returned or created it is staff data, not in the opt-in.
            drop_keys=(
                "pistoleado_operador_nombre",
                "flag_envio_usuario_nombre",
                "retornado_usuario_nombre",
                "visita_cobrada_usuario_nombre",
                "creado_por_usuario_nombre",
            ),
        ),
        # backend: envios_flex.subir_etiquetas or pedidos.crear_envio_flex (etiquetas_manual.py:68). screen: the
        # manual shipment forms of the Envíos Flex and Pedidos tabs.
        "logistica_etiquetas_envio_lookup_pedido": Entrada(
            "/api/etiquetas-envio/lookup-pedido",
            "Logística",
            "An order's customer and address, to ship it",
            ("envios_flex.subir_etiquetas", "pedidos.crear_envio_flex"),
            requiere=_PREPARACION,
        ),
        # backend: login only. screen: the pending orders tab (pedidos.ver_pendientes).
        "logistica_pedidos_simple": Entrada(
            "/api/pedidos-simple", "Logística", "Pending orders with their recipients", _EXPORT, requiere=_PREPARACION
        ),
        # backend and screen: ordenes.gestionar_turbo_routing (/turbo-routing); /todos has no screen (A1). The opt-in
        # is for customer data, not staff: courier names are dropped, as /turbo/motoqueros and
        # /turbo/asignaciones/resumen stay excluded (staff personal data).
        "logistica_turbo_asignaciones_hoy": Entrada(
            "/api/turbo/asignaciones/hoy",
            "Logística",
            "Today's Turbo assignments with their recipients, per courier",
            ("ordenes.gestionar_turbo_routing",),
            drop_keys=("nombre", "activo"),
            slice_rows="motoqueros.envios",  # no limit on the endpoint; pages the shipments
        ),
        "logistica_turbo_envios_pendientes": Entrada(
            "/api/turbo/envios/pendientes",
            "Logística",
            "Turbo shipments pending assignment",
            ("ordenes.gestionar_turbo_routing",),
            drop_keys=("motoquero_nombre",),
        ),
        "logistica_turbo_envios_todos": Entrada(
            "/api/turbo/envios/todos",
            "Logística",
            "Every Turbo shipment",
            ("ordenes.gestionar_turbo_routing",),
            drop_keys=("asignado_a",),
        ),
        "alertas_free_shipping_count": Entrada(
            "/api/free-shipping-alerts/count",
            "Alertas",
            "How many free shipping alerts",
            ("alertas.ver_free_shipping",),
        ),
    }
)


# Tickets (owner L-owner-0312-mcp: allowed, gated by the user's own permissions). The backend scopes visibility
# itself (_visible_tickets_filter, _check_acceso_ticket, internal comments only with tickets.gestionar); every
# entry also needs the screen permission (App.jsx:224,226,227). Each comment: backend gate / screen gate (§4.4).
LECTURA.update(
    {
        # backend: scoped list (tickets.py:1124). screen: /tickets (tickets.ver).
        "tickets_tickets": Entrada("/api/tickets/tickets", "Tickets", "Listar Tickets", ("tickets.ver",)),
        # backend: _visible_tickets_filter; another sector needs admin (tickets.py:589-610).
        "tickets_tickets_board": Entrada("/api/tickets/tickets/board", "Tickets", "Obtener Board", ("tickets.ver",)),
        # backend: login, scoped by tickets.ver (tickets.py:711).
        "tickets_tickets_mis_pendientes_count": Entrada(
            "/api/tickets/tickets/mis-pendientes/count", "Tickets", "Badge Count", ("tickets.ver",)
        ),
        # Backend: _check_acceso_ticket uses the same visibility rule as the ticket list.
        "tickets_tickets_item": Entrada(
            "/api/tickets/tickets/{ticket_id}", "Tickets", "Obtener Ticket", ("tickets.ver",)
        ),
        "tickets_tickets_adjuntos": Entrada(
            "/api/tickets/tickets/{ticket_id}/adjuntos", "Tickets", "Listar Adjuntos", ("tickets.ver",)
        ),
        "tickets_tickets_historial": Entrada(
            "/api/tickets/tickets/{ticket_id}/historial", "Tickets", "Obtener Historial", ("tickets.ver",)
        ),
        # backend: access check; internal comments need tickets.gestionar.
        "tickets_tickets_comentarios": Entrada(
            "/api/tickets/tickets/{ticket_id}/comentarios", "Tickets", "Listar Comentarios", ("tickets.ver",)
        ),
        # backend: access check (propuestas.py:89).
        "tickets_tickets_propuestas": Entrada(
            "/api/tickets/tickets/{ticket_id}/propuestas", "Tickets", "Listar Propuestas Pendientes", ("tickets.ver",)
        ),
        # backend: tickets.gestionar (tickets.py:1437). screen: ticket detail, assign control (TicketDetail.jsx:100).
        "tickets_tickets_asignables": Entrada(
            "/api/tickets/tickets/{ticket_id}/asignables",
            "Tickets",
            "Listar Usuarios Asignables",
            ("tickets.ver",),
            requiere=("tickets.gestionar",),
        ),
        # backend: tickets.triage.ejemplos (propuestas.py:276). screen: /tickets/triage/ejemplos.
        "tickets_tickets_triage_ejemplos": Entrada(
            "/api/tickets/tickets/triage/ejemplos", "Tickets", "Listar Ejemplos", ("tickets.triage.ejemplos",)
        ),
        # backend: login only. screen: /tickets (Tickets.jsx:134).
        "tickets_sectores": Entrada("/api/tickets/sectores", "Tickets", "Listar Sectores", ("tickets.ver",)),
        # backend: login only. screen: create modal.
        "tickets_sectores_tipos_ticket": Entrada(
            "/api/tickets/sectores/{sector_id}/tipos-ticket", "Tickets", "Listar Tipos Ticket Sector", ("tickets.ver",)
        ),
        # backend: login only. screen: ticket detail.
        "tickets_sectores_workflows": Entrada(
            "/api/tickets/sectores/{sector_id}/workflows", "Tickets", "Listar Workflows Sector", ("tickets.ver",)
        ),
        # backend: tickets.ver. screen: /tickets/admin only (TicketsAdmin.jsx:313): admin gate + backend gate.
        "tickets_sectores_usuarios": Entrada(
            "/api/tickets/sectores/{sector_id}/usuarios",
            "Tickets",
            "Listar Usuarios Sector",
            ("tickets.admin",),
            requiere=("tickets.ver",),
        ),
    }
)


# RRHH (owner L-owner-0312-mcp: allowed, gated by the user's own permissions). Every /rrhh/* screen needs rrhh.ver
# (App.jsx:195-204) except /rrhh/horas-extras (rrhh.ver_horas_extras). There is no team scoping in the backend or the
# UI: rrhh.ver sees every employee, on the screen and here. Each comment: backend gate / screen gate (§4.4).
LECTURA.update(
    {
        # backend: rrhh.ver (rrhh_empleados.py:428). screen: /rrhh/empleados (rrhh.ver).
        # The topbar birthday badge and the Cumpleaños screen (/cumpleanos): the module's own permission (owner 21/12).
        # Owner-approved login-only exception: self-service mobile attendance.
        "rrhh_cumpleanos_hoy": Entrada(
            "/api/rrhh/cumpleanos/hoy", "RRHH", "List today's birthdays (names and day only)", ("cumpleanos.ver",)
        ),
        "rrhh_cumpleanos": Entrada(
            "/api/rrhh/cumpleanos", "RRHH", "List a month's birthdays (names, day and month only)", ("cumpleanos.ver",)
        ),
        # The endpoint resolves the employee from the authenticated user; it accepts no target ID.
        "rrhh_fichaje_mobile_estado": Entrada(
            "/api/rrhh/fichaje-mobile/estado", "RRHH", "Read your own mobile attendance status", (), solo_login=True
        ),
        "rrhh_empleados": Entrada("/api/rrhh/empleados", "RRHH", "Listar Empleados", ("rrhh.ver",)),
        "rrhh_empleados_contadores": Entrada(
            "/api/rrhh/empleados/contadores", "RRHH", "Contadores Empleados", ("rrhh.ver",)
        ),
        "rrhh_empleados_filtros_opciones": Entrada(
            "/api/rrhh/empleados/filtros/opciones", "RRHH", "Opciones Filtros Empleados", ("rrhh.ver",)
        ),
        "rrhh_empleados_item": Entrada("/api/rrhh/empleados/{empleado_id}", "RRHH", "Obtener Empleado", ("rrhh.ver",)),
        "rrhh_empleados_documentos": Entrada(
            "/api/rrhh/empleados/{empleado_id}/documentos", "RRHH", "Listar Documentos", ("rrhh.ver",)
        ),
        "rrhh_empleados_historial": Entrada(
            "/api/rrhh/empleados/{empleado_id}/historial", "RRHH", "Listar Historial", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (rrhh_empleados.py:580). screen: /rrhh/sueldos (rrhh.ver). CUIL and bank data, same gate.
        "rrhh_empleados_datos_bancarios": Entrada(
            "/api/rrhh/empleados/datos-bancarios",
            "RRHH",
            "Listado de datos bancarios de empleados activos",
            ("rrhh.ver",),
        ),
        # backend: rrhh.ver. screen: employee document modal (rrhh.ver).
        "rrhh_tipos_documento": Entrada("/api/rrhh/tipos-documento", "RRHH", "Listar Tipos Documento", ("rrhh.ver",)),
        "rrhh_schema_legajo": Entrada("/api/rrhh/schema-legajo", "RRHH", "Listar Schema Legajo", ("rrhh.ver",)),
        "rrhh_motivos_baja": Entrada("/api/rrhh/motivos-baja", "RRHH", "Listar Motivos Baja", ("rrhh.ver",)),
        # backend: rrhh.ver (rrhh_cuenta_corriente.py:200). screen: /rrhh/cuenta-corriente.
        "rrhh_cuenta_corriente": Entrada(
            "/api/rrhh/cuenta-corriente", "RRHH", "Listar cuentas corrientes con saldo", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (:459). screen: herramientas tab (rrhh.ver).
        "rrhh_herramientas_item": Entrada(
            "/api/rrhh/herramientas/{empleado_id}", "RRHH", "Listar herramientas asignadas a un empleado", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (rrhh_presentismo.py:240). screen: /rrhh/presentismo.
        "rrhh_presentismo": Entrada("/api/rrhh/presentismo", "RRHH", "Get Presentismo Grilla", ("rrhh.ver",)),
        # backend: login only. screen: /rrhh/presentismo (rrhh.ver), stricter.
        "rrhh_motivos_ausencia": Entrada(
            "/api/rrhh/motivos-ausencia", "RRHH", "Listar Motivos Ausencia", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (rrhh_presentismo.py:787). screen: ART tab (rrhh.ver).
        "rrhh_art": Entrada("/api/rrhh/art", "RRHH", "List Art Casos", ("rrhh.ver",)),
        "rrhh_art_item": Entrada("/api/rrhh/art/{caso_id}", "RRHH", "Get Art Caso", ("rrhh.ver",)),
        # backend: rrhh.ver (rrhh_sanciones.py:455). screen: /rrhh/sanciones.
        "rrhh_sanciones": Entrada("/api/rrhh/sanciones", "RRHH", "List Sanciones", ("rrhh.ver",)),
        "rrhh_sanciones_item": Entrada("/api/rrhh/sanciones/{sancion_id}", "RRHH", "Get Sancion", ("rrhh.ver",)),
        "rrhh_tipos_sancion": Entrada("/api/rrhh/tipos-sancion", "RRHH", "List Tipos Sancion", ("rrhh.ver",)),
        "rrhh_textos_predefinidos_sancion": Entrada(
            "/api/rrhh/textos-predefinidos-sancion", "RRHH", "List Textos Predefinidos Sancion", ("rrhh.ver",)
        ),
        # backend: login only (static dictionary). screen: /rrhh/sanciones (rrhh.ver).
        "rrhh_sanciones_placeholders": Entrada(
            "/api/rrhh/sanciones/placeholders", "RRHH", "Get Placeholders Sancion", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (rrhh_vacaciones.py:147). screen: /rrhh/vacaciones.
        "rrhh_vacaciones_periodos": Entrada("/api/rrhh/vacaciones/periodos", "RRHH", "List Periodos", ("rrhh.ver",)),
        "rrhh_vacaciones_solicitudes": Entrada(
            "/api/rrhh/vacaciones/solicitudes", "RRHH", "List Solicitudes", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (rrhh_horarios.py:389). screen: /rrhh/horarios tabs (rrhh.ver).
        "rrhh_fichadas": Entrada(
            "/api/rrhh/fichadas", "RRHH", "Listar fichadas con filtros y paginación", ("rrhh.ver",)
        ),
        "rrhh_horarios": Entrada("/api/rrhh/horarios", "RRHH", "Listar configuraciones de horario", ("rrhh.ver",)),
        "rrhh_horarios_excepciones": Entrada(
            "/api/rrhh/horarios/excepciones", "RRHH", "Listar excepciones de horario", ("rrhh.ver",)
        ),
        "rrhh_horarios_empleados": Entrada(
            "/api/rrhh/horarios/{horario_id}/empleados", "RRHH", "Listar empleados asignados a un turno", ("rrhh.ver",)
        ),
        "rrhh_empleados_horarios": Entrada(
            "/api/rrhh/empleados/{empleado_id}/horarios", "RRHH", "Listar turnos asignados a un empleado", ("rrhh.ver",)
        ),
        # backend: rrhh.ver, local table (rrhh_horarios.py:768). screen: Hikvision tab, puedeGestionar (RRHHHorarios.jsx:677).
        "rrhh_hikvision_users_cache": Entrada(
            "/api/rrhh/hikvision/users-cache",
            "RRHH",
            "Leer usuarios Hikvision desde cache local",
            ("rrhh.ver",),
            requiere=("rrhh.gestionar",),
        ),
        # backend: rrhh.ver_horas_extras (rrhh_horas_extras.py:470). screen: /rrhh/horas-extras.
        "rrhh_horas_extras": Entrada(
            "/api/rrhh/horas-extras",
            "RRHH",
            "Listar bloques de HE con filtros y paginación",
            ("rrhh.ver_horas_extras",),
        ),
        "rrhh_horas_extras_alertas": Entrada(
            "/api/rrhh/horas-extras/alertas",
            "RRHH",
            "Listar alertas (default solo no leídas)",
            ("rrhh.ver_horas_extras",),
        ),
        "rrhh_horas_extras_resumen": Entrada(
            "/api/rrhh/horas-extras/resumen",
            "RRHH",
            "Resumen mensual: counts por estado + alertas no leídas",
            ("rrhh.ver_horas_extras",),
        ),
        "rrhh_horas_extras_item": Entrada(
            "/api/rrhh/horas-extras/{he_id}", "RRHH", "Detalle de un bloque HE", ("rrhh.ver_horas_extras",)
        ),
        "rrhh_horas_extras_historial_item": Entrada(
            "/api/rrhh/horas-extras/historial/{he_id}",
            "RRHH",
            "Historial append-only de un bloque HE",
            ("rrhh.ver_horas_extras",),
        ),
        # backend: _check_permiso default rrhh.ver (rrhh_reportes.py:214). screen: /rrhh/reportes tabs (rrhh.ver).
        "rrhh_reportes_presentismo_mensual": Entrada(
            "/api/rrhh/reportes/presentismo-mensual", "RRHH", "Reporte Presentismo Mensual", ("rrhh.ver",)
        ),
        "rrhh_reportes_sanciones_periodo": Entrada(
            "/api/rrhh/reportes/sanciones-periodo", "RRHH", "Reporte Sanciones Periodo", ("rrhh.ver",)
        ),
        "rrhh_reportes_vacaciones_resumen": Entrada(
            "/api/rrhh/reportes/vacaciones-resumen", "RRHH", "Reporte Vacaciones Resumen", ("rrhh.ver",)
        ),
        "rrhh_reportes_cuenta_corriente_resumen": Entrada(
            "/api/rrhh/reportes/cuenta-corriente-resumen", "RRHH", "Reporte Cuenta Corriente Resumen", ("rrhh.ver",)
        ),
        "rrhh_reportes_horas_trabajadas": Entrada(
            "/api/rrhh/reportes/horas-trabajadas", "RRHH", "Reporte Horas Trabajadas", ("rrhh.ver",)
        ),
        # backend: rrhh.ver (:316). screen: print modal behind puedeImprimir (RRHHPresentismo.jsx:920,964).
        "rrhh_reportes_horarios_documento": Entrada(
            "/api/rrhh/reportes/horarios-documento",
            "RRHH",
            "Reporte Horarios Documento",
            ("rrhh.ver",),
            requiere=("documentos.imprimir",),
        ),
    }
)

# Company mail (handoffs/mail-imap-plan.md E7): the user's MCP reads only the mailboxes assigned to them (the endpoints
# scope it: another mailbox is a 404); reading a mail through the MCP is audited like on the screen.
LECTURA.update(
    {
        "crm_mail_mis_buzones": Entrada(
            "/api/mail/mis-buzones", "CRM", "Buzones de mail asignados a vos (dirección y nombre)", ("mail.ver",)
        ),
        "crm_mail_mensajes": Entrada(
            "/api/mail/mensajes",
            "CRM",
            "Mails de tus buzones, del más nuevo: buscar por asunto o remitente, recibidos o enviados, sin vincular, "
            "o los de un cliente (cliente_cust_id) o proveedor (proveedor_id)",
            ("mail.ver",),
        ),
        "crm_mail_mensaje": Entrada(
            "/api/mail/mensajes/{mensaje_id}",
            "CRM",
            "Un mail completo de tus buzones: texto nuevo, original, adjuntos y su conversación (queda auditado)",
            ("mail.ver",),
        ),
        "crm_mail_borradores": Entrada(
            "/api/mail/borradores", "CRM", "Tus borradores de mail (los de la pantalla y los de la IA)", ("mail.ver",)
        ),
    }
)


@dataclass
class LecturaTool(tools.BuiltTool):
    # One built tool per entry (its OpenAPI parameters); empty for the catalog tool.
    lectores: dict[str, tools.BuiltTool] = field(default_factory=dict)


# The tacticals attachment file: excluded here, the only MCP module allowed to name the tacticals routes
# (tests/mcp/test_mcp_no_escribe_cargas.py).
tools.EXCLUDED_ROUTES["/api/tacticals/{tactical_id}/cobranza/adjuntos/{adjunto_id}"] = (
    "a collection attachment file (binary); its list is read through tactical_cobranza_adjuntos"
)

# Sell in / sell out (owner 2026-12-15: "dijimos que el mcp tendría que tener acceso a todo"). Each entry carries the
# permission of its screen; the endpoint still runs as the user with its own checks, seller scope and masking.
LECTURA.update(
    {
        "sell_in_compras": Entrada(
            "/api/sell-in/compras",
            "Sell in",
            "Sell-in purchases (brand bonuses applied to purchases)",
            ("sell_in.ver",),
        ),
        "sell_in_compras_resumen": Entrada(
            "/api/sell-in/compras/resumen", "Sell in", "Sell-in purchases summary", ("sell_in.ver",)
        ),
        "sell_in_compra": Entrada(
            "/api/sell-in/compras/{compra_id}",
            "Sell in",
            "One sell-in purchase with its items and costs",
            ("sell_in.ver",),
            strip_costs=True,
        ),
        # The load form's lookups: sell_in.gestionar (backend requiere_gestionar) inside /sell-in.
        "sell_in_compras_prefill": Entrada(
            "/api/sell-in/compras/prefill",
            "Sell in",
            "Prefill of a new sell-in purchase (load form)",
            ("sell_in.gestionar",),
            requiere=("sell_in.ver",),
        ),
        "sell_in_compras_operaciones": Entrada(
            "/api/sell-in/compras/operaciones",
            "Sell in",
            "ERP purchase operations a sell-in purchase can use",
            ("sell_in.gestionar",),
            requiere=("sell_in.ver",),
        ),
        "sell_in_compras_operacion_productos": Entrada(
            "/api/sell-in/compras/operaciones/{pedido_id}/productos",
            "Sell in",
            "Products of an ERP purchase operation",
            ("sell_in.gestionar",),
            requiere=("sell_in.ver",),
        ),
        "sell_in_compras_operacion_facturado": Entrada(
            "/api/sell-in/compras/operaciones/{pedido_id}/facturado",
            "Sell in",
            "Invoiced lines of an ERP purchase operation, with cost",
            ("sell_in.gestionar",),
            strip_costs=True,
            requiere=("sell_in.ver",),
        ),
        "sell_in_bonos": Entrada("/api/sell-in/bonos", "Sell in", "Brand sell-in bonuses", ("sell_in.ver",)),
        "sell_in_bono": Entrada("/api/sell-in/bonos/{bono_id}", "Sell in", "One brand sell-in bonus", ("sell_in.ver",)),
        "sell_in_bono_alcance": Entrada(
            "/api/sell-in/bonos/{bono_id}/alcance",
            "Sell in",
            "Products a brand sell-in bonus applies to",
            ("sell_in.ver",),
        ),
        # The sell-out tab lives in /sell-in (App.jsx:152): sell_in.ver to open the page, sell_out.* for the endpoint.
        "sell_out_campanas": Entrada(
            "/api/sell-out/campanas", "Sell out", "Sell-out campaigns", ("sell_out.ver",), requiere=("sell_in.ver",)
        ),
        "sell_out_campana": Entrada(
            "/api/sell-out/campanas/{campana_id}",
            "Sell out",
            "One sell-out campaign",
            ("sell_out.ver",),
            requiere=("sell_in.ver",),
        ),
        "sell_out_campana_consumos": Entrada(
            "/api/sell-out/campanas/{campana_id}/consumos",
            "Sell out",
            "Sales that consumed a sell-out campaign",
            ("sell_out.ver",),
            requiere=("sell_in.ver",),
        ),
        "sell_out_campana_renovacion": Entrada(
            "/api/sell-out/campanas/{campana_id}/renovacion",
            "Sell out",
            "Renewal proposal of a sell-out campaign",
            ("sell_out.gestionar",),
            requiere=("sell_in.ver",),
        ),
        "sell_out_campana_reparto_vista_previa": Entrada(
            "/api/sell-out/campanas/{campana_id}/reparto/vista-previa",
            "Sell out",
            "Preview of a sell-out campaign's allocation",
            ("sell_out.gestionar", "sell_out.repartir"),
            requiere=("sell_in.ver",),
        ),
        # Backend: <tipo>.ver per tipo (tacticals.py:78); screen: /sell-in (sell_in.ver).
        "tacticals": Entrada(
            "/api/tacticals", "Tacticals", "Tacticals (sell in / sell out) the user can read, by type", ("sell_in.ver",)
        ),
        "tacticals_cargas_pendientes": Entrada(
            "/api/tacticals/cargas-pendientes", "Tacticals", "Tactical loads pending approval", ("sell_in.ver",)
        ),
        "tactical": Entrada("/api/tacticals/{tactical_id}", "Tacticals", "One tactical", ("sell_in.ver",)),
        "tactical_cobranza_adjuntos": Entrada(
            "/api/tacticals/{tactical_id}/cobranza/adjuntos",
            "Tacticals",
            "Collection attachments of a tactical (list, not the files)",
            ("sell_in.gestionar", "sell_out.gestionar"),
            requiere=("sell_in.ver",),
        ),
        "costo_si_sospechosas": Entrada(
            "/api/costo-si/sospechosas", "Costo SI", "Suspicious sell-in costs", ("sell_in.ver",)
        ),
        "costo_si_sospechosas_resumen": Entrada(
            "/api/costo-si/sospechosas/resumen", "Costo SI", "Suspicious sell-in costs summary", ("sell_in.ver",)
        ),
        "costo_si_item": Entrada(
            "/api/costo-si/{item_id}", "Costo SI", "Sell-in cost of one product", ("sell_in.ver",), strip_costs=True
        ),
        # Backend _CON_COSTO (ventas_ml.py:49-50): ver_dashboard + ver_rentabilidad; screen: /dashboard-metricas-ml.
        "ventas_ml": Entrada(
            "/api/ventas-ml",
            "Ventas ML",
            "ML sales with profitability",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "ventas_ml_detalladas": Entrada(
            "/api/ventas-ml/detalladas",
            "Ventas ML",
            "Detailed ML sales with profitability",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "ventas_ml_operaciones_con_metricas": Entrada(
            "/api/ventas-ml/operaciones-con-metricas",
            "Ventas ML",
            "ML operations with their metrics",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "ventas_ml_stats": Entrada("/api/ventas-ml/stats", "Ventas ML", "ML sales stats", ("ventas_ml.ver_dashboard",)),
        "ventas_ml_top_productos": Entrada(
            "/api/ventas-ml/top-productos", "Ventas ML", "Top ML products by sales", ("ventas_ml.ver_dashboard",)
        ),
        "ventas_ml_por_marca": Entrada(
            "/api/ventas-ml/por-marca", "Ventas ML", "ML sales by brand", ("ventas_ml.ver_dashboard",)
        ),
        # Backend require_algun_permiso; costs only with ventas_ml.ver_rentabilidad (dashboard_ml.py:215).
        "dashboard_ml_metricas_generales": Entrada(
            "/api/dashboard-ml/metricas-generales",
            "Ventas ML",
            "ML dashboard general metrics",
            ("ml_metricas.ver", "ventas_ml.ver_dashboard"),
            strip_costs=True,
        ),
        "dashboard_ml_por_marca": Entrada(
            "/api/dashboard-ml/por-marca",
            "Ventas ML",
            "ML dashboard by brand, with profitability",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "dashboard_ml_por_categoria": Entrada(
            "/api/dashboard-ml/por-categoria",
            "Ventas ML",
            "ML dashboard by category, with profitability",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "dashboard_ml_por_dia": Entrada(
            "/api/dashboard-ml/por-dia",
            "Ventas ML",
            "ML dashboard by day, with profitability",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "dashboard_ml_top_productos": Entrada(
            "/api/dashboard-ml/top-productos",
            "Ventas ML",
            "ML dashboard top products, with profitability",
            ("ventas_ml.ver_dashboard",),
            strip_costs=True,
            requiere=("ventas_ml.ver_rentabilidad",),
        ),
        "dashboard_ml_por_logistica": Entrada(
            "/api/dashboard-ml/por-logistica",
            "Ventas ML",
            "ML dashboard by logistics type",
            ("ventas_ml.ver_dashboard",),
        ),
        "dashboard_ml_marcas_disponibles": Entrada(
            "/api/dashboard-ml/marcas-disponibles",
            "Ventas ML",
            "Brands available in the ML dashboard",
            ("ventas_ml.ver_dashboard",),
        ),
        "dashboard_ml_categorias_disponibles": Entrada(
            "/api/dashboard-ml/categorias-disponibles",
            "Ventas ML",
            "Categories available in the ML dashboard",
            ("ventas_ml.ver_dashboard",),
        ),
        "dashboard_ml_mis_marcas": Entrada(
            "/api/dashboard-ml/mis-marcas",
            "Ventas ML",
            "The user's brands in the ML dashboard",
            ("ventas_ml.ver_dashboard",),
        ),
        # Screen /dashboard-ventas-fuera (App.jsx:183); backend scopes rows by seller and blanks cost/ganancia/markup by permission (ventas_fuera_ml.py:203-222).
        "ventas_fuera_ml": Entrada(
            "/api/ventas-fuera-ml", "Ventas por fuera", "Sales outside ML", ("ventas_fuera.ver_dashboard",)
        ),
        "ventas_fuera_ml_operaciones": Entrada(
            "/api/ventas-fuera-ml/operaciones",
            "Ventas por fuera",
            "Operations outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_operaciones_count": Entrada(
            "/api/ventas-fuera-ml/operaciones/count",
            "Ventas por fuera",
            "Count of operations outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_stats": Entrada(
            "/api/ventas-fuera-ml/stats",
            "Ventas por fuera",
            "Stats of sales outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_por_marca": Entrada(
            "/api/ventas-fuera-ml/por-marca",
            "Ventas por fuera",
            "Sales outside ML by brand",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_top_productos": Entrada(
            "/api/ventas-fuera-ml/top-productos",
            "Ventas por fuera",
            "Top products outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_metrica": Entrada(
            "/api/ventas-fuera-ml/metricas/{metrica_id}",
            "Ventas por fuera",
            "One metric row outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_overrides": Entrada(
            "/api/ventas-fuera-ml/overrides",
            "Ventas por fuera",
            "Manual overrides of sales outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ventas_fuera_ml_jerarquia_productos": Entrada(
            "/api/ventas-fuera-ml/jerarquia-productos",
            "Ventas por fuera",
            "Product hierarchy for the outside-ML filters",
            ("ventas_fuera.ver_dashboard",),
        ),
        # Rentabilidad tab of /dashboard-ventas-fuera, same gate.
        "rentabilidad_fuera": Entrada(
            "/api/rentabilidad-fuera",
            "Ventas por fuera",
            "Profitability of sales outside ML",
            ("ventas_fuera.ver_dashboard",),
        ),
        "rentabilidad_fuera_buscar_productos": Entrada(
            "/api/rentabilidad-fuera/buscar-productos",
            "Ventas por fuera",
            "Product search for the outside-ML profitability",
            ("ventas_fuera.ver_dashboard",),
        ),
        "rentabilidad_fuera_filtros": Entrada(
            "/api/rentabilidad-fuera/filtros",
            "Ventas por fuera",
            "Filters of the outside-ML profitability",
            ("ventas_fuera.ver_dashboard",),
        ),
        # "Vinculaciones TN" window (tn-vinculaciones): the per-variant TN links, read-only here.
        "tn_vinculaciones_resumen": Entrada(
            "/api/tn-vinculaciones/resumen", "Tienda Nube", "TN link counts per tab", ("tn.vinculaciones.ver",)
        ),
        "tn_vinculaciones": Entrada(
            "/api/tn-vinculaciones", "Tienda Nube", "TN variant links of one tab", ("tn.vinculaciones.ver",)
        ),
        "tn_vinculaciones_historial": Entrada(
            "/api/tn-vinculaciones/{tn_variant_id}/historial",
            "Tienda Nube",
            "Correction history of a TN variant link",
            ("tn.vinculaciones.ver",),
        ),
        "tn_vinculaciones_items": Entrada(
            "/api/tn-vinculaciones/items", "Tienda Nube", "Item search to link a TN variant", ("tn.vinculaciones.ver",)
        ),
        # "Pedidos" tab (tn-pedidos-sombra): the shadow of the GBP order Pricing would send per TN order, read-only.
        "tn_pedidos_sombra_resumen": Entrada(
            "/api/tn-vinculaciones/pedidos/resumen",
            "Tienda Nube",
            "TN order shadow counts per filter and GBP st_id per payment kind",
            ("tn.vinculaciones.ver",),
        ),
        "tn_pedidos_sombra": Entrada(
            "/api/tn-vinculaciones/pedidos",
            "Tienda Nube",
            "TN orders vs the GBP order Pricing would send (shadow)",
            ("tn.vinculaciones.ver",),
        ),
        "tn_pedidos_sombra_detalle": Entrada(
            "/api/tn-vinculaciones/pedidos/{tn_order_id}",
            "Tienda Nube",
            "Shadow comparison of one TN order with its GBP order",
            ("tn.vinculaciones.ver",),
        ),
        # "Envío a GBP" panel of the same tab (tn-pedidos-gbp): the switch, send rows, history and backlog comparison.
        # Read-only here; turning the switch on/off is a PUT that stays in the screen.
        "tn_pedidos_gbp": Entrada(
            "/api/tn-pedidos-gbp",
            "Tienda Nube",
            "Switch and send rows of the TN orders Pricing creates in GBP",
            ("tn.vinculaciones.ver",),
        ),
        "tn_pedidos_gbp_cambios": Entrada(
            "/api/tn-pedidos-gbp/cambios",
            "Tienda Nube",
            "Who turned the TN-orders-to-GBP switch on or off, and when",
            ("tn.vinculaciones.ver",),
        ),
        "tn_pedidos_gbp_comparacion": Entrada(
            "/api/tn-pedidos-gbp/comparacion-backlog",
            "Tienda Nube",
            "TN orders since 01/10: the shadow against what GBP did, with unexplained differences",
            ("tn.vinculaciones.ver",),
        ),
        # Screen /dashboard-tienda-nube (App.jsx:185); backend router ventas_tn.ver_dashboard, costs only with ventas_tn.ver_ganancia (@_sin_costo).
        "ventas_tienda_nube": Entrada(
            "/api/ventas-tienda-nube", "Tienda Nube", "Tienda Nube sales", ("ventas_tn.ver_dashboard",)
        ),
        "ventas_tienda_nube_stats": Entrada(
            "/api/ventas-tienda-nube/stats", "Tienda Nube", "Tienda Nube sales stats", ("ventas_tn.ver_dashboard",)
        ),
        "ventas_tienda_nube_operaciones": Entrada(
            "/api/ventas-tienda-nube/operaciones", "Tienda Nube", "Tienda Nube operations", ("ventas_tn.ver_dashboard",)
        ),
        "ventas_tienda_nube_operaciones_count": Entrada(
            "/api/ventas-tienda-nube/operaciones/count",
            "Tienda Nube",
            "Count of Tienda Nube operations",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_por_marca": Entrada(
            "/api/ventas-tienda-nube/por-marca",
            "Tienda Nube",
            "Tienda Nube sales by brand",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_top_productos": Entrada(
            "/api/ventas-tienda-nube/top-productos",
            "Tienda Nube",
            "Top Tienda Nube products",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_por_categoria": Entrada(
            "/api/ventas-tienda-nube/por-categoria",
            "Tienda Nube",
            "Tienda Nube sales by category",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_por_subcategoria": Entrada(
            "/api/ventas-tienda-nube/por-subcategoria",
            "Tienda Nube",
            "Tienda Nube sales by subcategory",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_metrica": Entrada(
            "/api/ventas-tienda-nube/metricas/{metrica_id}",
            "Tienda Nube",
            "One Tienda Nube metric row",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_metodos_pago": Entrada(
            "/api/ventas-tienda-nube/metodos-pago",
            "Tienda Nube",
            "Tienda Nube sales by payment method",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_jerarquia_productos": Entrada(
            "/api/ventas-tienda-nube/jerarquia-productos",
            "Tienda Nube",
            "Product hierarchy for the Tienda Nube filters",
            ("ventas_tn.ver_dashboard",),
        ),
        "ventas_tienda_nube_overrides": Entrada(
            "/api/ventas-tienda-nube/overrides",
            "Tienda Nube",
            "Manual overrides of Tienda Nube sales",
            ("ventas_tn.ver_dashboard",),
        ),
        # Rentabilidad tab of /dashboard-tienda-nube, same gate.
        "rentabilidad_tienda_nube": Entrada(
            "/api/rentabilidad-tienda-nube", "Tienda Nube", "Tienda Nube profitability", ("ventas_tn.ver_dashboard",)
        ),
        "rentabilidad_tienda_nube_filtros": Entrada(
            "/api/rentabilidad-tienda-nube/filtros",
            "Tienda Nube",
            "Filters of the Tienda Nube profitability",
            ("ventas_tn.ver_dashboard",),
        ),
        "rentabilidad_tienda_nube_buscar_productos": Entrada(
            "/api/rentabilidad-tienda-nube/buscar-productos",
            "Tienda Nube",
            "Product search for the Tienda Nube profitability",
            ("ventas_tn.ver_dashboard",),
        ),
        # Screen /ml-ventas-listado (App.jsx:217); backend require_permission(ml_ops.ver), local data only. The
        # listing, its KPIs and one order are the curated ventas_ml / venta_ml tools.
        "ml_ventas_ops_sales_sync_status": Entrada(
            "/api/ml-ventas-ops/sales/sync-status",
            "Ventas ML (operaciones)",
            "Sync status of the ML sales listing",
            ("ml_ops.ver",),
        ),
        "ml_ventas_ops_pack": Entrada(
            "/api/ml-ventas-ops/packs/{pack_id}",
            "Ventas ML (operaciones)",
            "One ML pack (cart) with its sales",
            ("ml_ops.ver",),
            strip_costs=True,
        ),
    }
)


# The rest of the app, slice A (owner 2026-12-15, "acceso a todo"): each GET takes the permission of the screen that
# shows it. A GET no screen calls takes its module's screen; with no screen in the module, the Admin panel's (fail
# closed). Login-only screens of the web app (the top bar, the Ctrl+P calculator, Mis sub-PMs) stay login-only here.
_ADMIN = ("admin.ver_panel",)
_LOGIN: tuple[str, ...] = ()
# Offsets are edited from the Rentabilidad tabs of ventas por fuera and Tienda Nube (ModalOffset).
_OFFSET_MODAL = ("ventas_fuera.ver_dashboard", "ventas_tn.ver_dashboard")
_EMPRESAS = (*_PROVEEDORES, *_CHEQUES, *_CC, *_DEPOSITO, "administracion.ver_caja")
_AUDITORIA_FILTROS = ("productos.ver", "productos.ver_tienda", "ml_ops.ver")
_NOTIFICACIONES = ("reportes.ver_notificaciones",)
_NOTIF_PROPIO = ("notificaciones.ver",)  # the module's own permission (owner 21/12), on top of the screen's


def _resto(
    path: str,
    modulo: str,
    descripcion: str,
    permiso_ui: tuple[str, ...],
    requiere: tuple[str, ...] = (),
    *,
    strip_costs: bool = False,
    drop_keys: tuple[str, ...] = (),
) -> Entrada:
    return Entrada(
        path,
        modulo,
        descripcion,
        permiso_ui,
        strip_costs=strip_costs,
        drop_keys=drop_keys,
        requiere=requiere,
        solo_login=not permiso_ui,
    )


LECTURA.update(
    {
        # Admin panel (comisiones, subcategorías) and the companies every money screen picks from.
        "admin_comisiones_grupo": _resto(
            "/api/admin/comisiones/{grupo_id}", "Admin", "Commission per price list of a group (legacy)", _ADMIN
        ),
        "admin_comision": _resto(
            "/api/admin/comision/{pricelist_id}/{grupo_id}",
            "Admin",
            "Commission of one price list and group (legacy)",
            _ADMIN,
        ),
        "admin_subcategorias_grupos": _resto(
            "/api/admin/subcategorias-grupos", "Admin", "Subcategories and their commission group", _ADMIN
        ),
        "admin_grupos_comision": _resto("/api/admin/grupos-comision", "Admin", "Commission groups", _ADMIN),
        "admin_subcategorias_categorias": _resto(
            "/api/admin/subcategorias-categorias", "Admin", "Subcategories by category", _ADMIN
        ),
        "admin_tipo_cambio_actual": _resto(
            "/api/admin/tipo-cambio-actual", "Admin", "Current USD exchange rate (buy and sell)", _ADMIN
        ),
        "admin_empresas": _resto("/api/admin/empresas", "Administración", "The group's companies", _EMPRESAS),
        # Alerts: the top bar shows the active ones to everyone; Gestión de alertas manages them.
        "alertas_activas": _resto("/api/alertas/activas", "Alertas", "Active alerts shown to you", _LOGIN),
        "alertas_configuracion": _resto(
            "/api/alertas/configuracion",
            "Alertas",
            "Global alert settings, read-only (how many alerts show at once)",
            _LOGIN,
        ),
        "alertas_configuracion_global": _resto(
            "/api/alertas/configuracion/global",
            "Alertas",
            "Global alert settings",
            ("alertas.gestionar",),
            requiere=("alertas.configurar",),
        ),
        "alertas": _resto("/api/alertas", "Alertas", "All alerts (Gestión de alertas)", ("alertas.gestionar",)),
        "alerta": _resto("/api/alertas/{alerta_id}", "Alertas", "One alert", ("alertas.gestionar",)),
        # Audit: Últimos cambios, and the product change history of Productos, Tienda and Publicaciones ML. The
        # endpoints themselves mask the values before and after (services.auditoria_costos: what the web shows), so
        # the reader adds no strip of its own: one rule for the web and the AI.
        "producto_auditoria": _resto(
            "/api/productos/{producto_id}/auditoria",
            "Auditoría",
            "Change history of one product",
            _AUDITORIA_FILTROS,
        ),
        "auditoria_ultimos_cambios": _resto(
            "/api/auditoria/ultimos-cambios",
            "Auditoría",
            "Latest product changes",
            ("productos.ver_auditoria",),
        ),
        "auditoria": _resto("/api/auditoria", "Auditoría", "Audit log", ("productos.ver_auditoria",)),
        "auditoria_tipos_accion": _resto(
            "/api/auditoria/tipos-accion", "Auditoría", "Audit action types (filter)", _AUDITORIA_FILTROS
        ),
        "auditoria_usuarios": _resto(
            "/api/auditoria/usuarios", "Auditoría", "Users found in the audit log (filter)", _AUDITORIA_FILTROS
        ),
        # Commissions: the Ctrl+P calculator is open to every signed-in user; versions live in the Admin panel.
        "comisiones_calculadas": _resto(
            "/api/comisiones/calculadas", "Comisiones", "ML commissions per price list (calculator)", _LOGIN
        ),
        "comisiones_grupos": _resto("/api/comisiones/grupos", "Comisiones", "Commission groups", _ADMIN),
        "comisiones_version": _resto(
            "/api/comisiones/version/{version_id}", "Comisiones", "One commission version", _ADMIN
        ),
        "comisiones_versiones": _resto("/api/comisiones/versiones", "Comisiones", "Commission versions", _ADMIN),
        "comisiones_vigente": _resto(
            "/api/comisiones/vigente", "Comisiones", "The commission version in force", _ADMIN
        ),
        "tipo_cambio_actual": _resto(
            "/api/tipo-cambio/actual", "Tipo de cambio", "Current USD exchange rate (calculator)", _LOGIN
        ),
        "tipo_cambio_fecha": _resto(
            "/api/tipo-cambio/fecha/{fecha}",
            "Tipo de cambio",
            "USD exchange rate on a date (cost editor of ventas por fuera)",
            ("ventas_fuera.ver_dashboard", "ventas_fuera.ver_metricas_pdf"),
        ),
        # Offsets: ModalOffset (Rentabilidad tabs), the Productos offsets column and the Sell in groups tab.
        "offset_grupos": _resto("/api/offset-grupos", "Offsets", "Offset groups", (*_OFFSET_MODAL, "sell_in.ver")),
        "offset_grupos_alcance": _resto(
            "/api/offset-grupos-alcance",
            "Offsets",
            "Offset groups with their scope (Sell in, Grupos tab)",
            ("sell_in.ver",),
            requiere=("grupos.ver",),
        ),
        "offset_grupo_aprobadas_afectadas": _resto(
            "/api/offset-grupos/{grupo_id}/aprobadas-afectadas",
            "Offsets",
            "Approved tacticals a group change would touch",
            ("sell_in.ver",),
            requiere=("grupos.ver", "config.editar_constantes"),
        ),
        "offset_grupo_filtros": _resto(
            "/api/offset-grupos/{grupo_id}/filtros",
            "Offsets",
            "Filters of an offset group",
            (*_OFFSET_MODAL, "productos.ver"),
        ),
        "offset_filtros_opciones": _resto(
            "/api/offset-filtros-opciones", "Offsets", "Options of the offset filters", _OFFSET_MODAL
        ),
        "offsets_ganancia": _resto(
            "/api/offsets-ganancia", "Offsets", "Profit offsets", (*_OFFSET_MODAL, "productos.ver")
        ),
        "offset_grupo_consumo": _resto(
            "/api/offset-grupos/{grupo_id}/consumo", "Offsets", "How much of a group's limit is used", _OFFSET_MODAL
        ),
        "offset_grupos_resumen": _resto(
            "/api/offset-grupos-resumen", "Offsets", "Summary of offset groups and their use", _OFFSET_MODAL
        ),
        "offset_individuales_resumen": _resto(
            "/api/offset-individuales-resumen", "Offsets", "Summary of single-product offsets", _OFFSET_MODAL
        ),
        "offset_consumo": _resto(
            "/api/offsets/{offset_id}/consumo", "Offsets", "How much of an offset's limit is used", _OFFSET_MODAL
        ),
        "offsets_con_limites_resumen": _resto(
            "/api/offsets-con-limites-resumen", "Offsets", "Summary of offsets with limits", _OFFSET_MODAL
        ),
        "buscar_productos_catalogo": _resto(
            "/api/buscar-productos-catalogo",
            "Offsets",
            "Search the product catalogue (offset and tactical pickers), within your PM brands",
            (*_OFFSET_MODAL, "sell_in.ver"),
        ),
        # Notifications: the bell is in every page's top bar; the Notificaciones page has the rest. A notification carries the
        # sale's cost (costo_operacion, costo_actual, costo_envio) that the endpoint does not mask: dropped here without
        # productos.ver_costos, like every curated tool.
        "notificaciones_agrupadas": _resto(
            "/api/notificaciones/agrupadas",
            "Notificaciones",
            "Your notifications, grouped (the bell)",
            _NOTIF_PROPIO,
            strip_costs=True,
        ),
        "notificaciones_stats": _resto(
            "/api/notificaciones/stats", "Notificaciones", "Counts of your notifications (the bell)", _NOTIF_PROPIO
        ),
        "notificaciones": _resto(
            "/api/notificaciones",
            "Notificaciones",
            "Your notifications",
            _NOTIFICACIONES,
            _NOTIF_PROPIO,
            strip_costs=True,
        ),
        "notificaciones_total": _resto(
            "/api/notificaciones/total", "Notificaciones", "Total of your notifications", _NOTIFICACIONES, _NOTIF_PROPIO
        ),
        "notificaciones_dashboard": _resto(
            "/api/notificaciones/dashboard",
            "Notificaciones",
            "Notifications dashboard",
            _NOTIFICACIONES,
            _NOTIF_PROPIO,
            strip_costs=True,
        ),
        "notificaciones_ignoradas": _resto(
            "/api/notificaciones/ignoradas",
            "Notificaciones",
            "Ignored notification rules",
            _NOTIFICACIONES,
            _NOTIF_PROPIO,
        ),
        "notificaciones_ignoradas_stats": _resto(
            "/api/notificaciones/ignoradas/stats",
            "Notificaciones",
            "Counts of ignored notifications",
            _NOTIFICACIONES,
            _NOTIF_PROPIO,
        ),
        "notificaciones_suscripciones_mias": _resto(
            "/api/notificaciones/suscripciones/me",
            "Notificaciones",
            "Your notification subscriptions",
            _NOTIFICACIONES,
            _NOTIF_PROPIO,
        ),
        "notificaciones_suscripciones_usuario": _resto(
            "/api/notificaciones/suscripciones/usuarios/{usuario_id}",
            "Notificaciones",
            "A user's notification subscriptions (Admin, permissions panel)",
            _ADMIN,
            requiere=("notificaciones.gestionar",),
        ),
        # Document designer, and the printing of RMA documents.
        "document_templates_contextos": _resto(
            "/api/document-templates/contextos", "Documentos", "Document template contexts", ("documentos.disenar",)
        ),
        "document_templates_variables": _resto(
            "/api/document-templates/variables/{contexto}",
            "Documentos",
            "Variables a template context offers",
            ("documentos.disenar",),
        ),
        "document_templates": _resto(
            "/api/document-templates",
            "Documentos",
            "Document templates",
            ("documentos.disenar", "rma.ver"),
            requiere=("documentos.imprimir",),
        ),
        "document_template": _resto(
            "/api/document-templates/{template_id}",
            "Documentos",
            "One document template",
            ("documentos.disenar", "rma.ver"),
            requiere=("documentos.imprimir",),
        ),
        # Mis sub-PMs has no permission of its own: the endpoints return only the caller's own brands.
        "marcas_pm_mis_titularidades": _resto(
            "/api/marcas-pm/mis-titularidades", "Marcas PM", "Brand and category pairs you own", _LOGIN
        ),
        "marcas_pm_sub_pms": _resto("/api/marcas-pm/sub-pms", "Marcas PM", "Sub-PMs of your brands", _LOGIN),
        "marcas_pm_sub_pms_usuario": _resto(
            "/api/marcas-pm/sub-pms/usuario/{usuario_id}",
            "Marcas PM",
            "A user's sub-PM assignments, within your brands",
            _LOGIN,
        ),
        "marcas_pm_sub_pms_scope": _resto(
            "/api/marcas-pm/sub-pms/scope", "Marcas PM", "Brands you may assign sub-PMs on", _LOGIN
        ),
        "marcas_pm_sub_pms_conteos": _resto(
            "/api/marcas-pm/sub-pms/conteos", "Marcas PM", "Sub-PM counts per user (Admin)", _ADMIN
        ),
        # Ventas por fuera: sellers left out of the dashboard.
        "vendedores_excluidos": _resto(
            "/api/vendedores-excluidos",
            "Ventas por fuera",
            "Sellers left out of the dashboard",
            ("ventas_fuera.ver_dashboard",),
        ),
        "vendedores_excluidos_disponibles": _resto(
            "/api/vendedores-excluidos/disponibles",
            "Ventas por fuera",
            "Sellers that can be left out",
            ("ventas_fuera.ver_dashboard",),
        ),
        "vendedores_excluidos_ids": _resto(
            "/api/vendedores-excluidos/ids",
            "Ventas por fuera",
            "Ids of the sellers left out",
            ("ventas_fuera.ver_dashboard",),
        ),
        "ml_ops_order_metrics_health": _resto(
            "/api/ml-ops/order-metrics/health",
            "Ventas ML (operaciones)",
            "Health of the ML order metrics",
            ("ml_ops.ver",),
        ),
        # No screen in their module: the Admin panel's permission.
        "commercial_transactions": _resto(
            "/api/commercial-transactions", "ERP", "ERP commercial transactions (stored copy)", _ADMIN
        ),
        "commercial_transactions_stats": _resto(
            "/api/commercial-transactions/stats", "ERP", "Counts of the stored ERP transactions", _ADMIN
        ),
        "usuarios_erp": _resto("/api/usuarios-erp", "ERP", "ERP users (stored copy)", _ADMIN),
        "usuario_erp": _resto("/api/usuarios-erp/{user_id}", "ERP", "One ERP user (stored copy)", _ADMIN),
        "ml_catalog_status": _resto(
            "/api/ml-catalog/catalog-status", "Catálogo ML", "Catalog competition status of publications", _ADMIN
        ),
        "ml_catalog_status_mla": _resto(
            "/api/ml-catalog/catalog-status/{mla_id}", "Catálogo ML", "Catalog competition status of one MLA", _ADMIN
        ),
        "sync_ml_listas": _resto("/api/sync-ml/listas", "Sync ML", "Price lists synced to ML", _ADMIN),
        "tienda_nube_clientes_reporte": _resto(
            "/api/tienda-nube/ordenes/clientes-reporte",
            "Tienda Nube",
            "Counts of Tienda Nube orders by customer data",
            _ADMIN,
        ),
    }
)


# Slice C. Customer contact data (owner, inventario 7.2: "Sí, igual que en la web"): read exactly when the web shows
# it, with the screen's gate; the web scopes no Clientes list per seller, so neither does the MCP. The backend asks
# only a login for /api/clientes and /api/cuentas-corrientes; the MCP takes the screen's gate (App.jsx).
_CLIENTES = ("clientes.ver",)  # /clientes (App.jsx:190)
_CTAS_CTES = ("reportes.ver_cuentas_corrientes",)  # /cuentas-corrientes (App.jsx:205)
# /consultas/ranking (App.jsx:217). The endpoint scopes a ver_mi_ranking user to their own PM rows; the web shows the
# stock valuation at cost to both, so there is no cost strip (one rule: what the web shows).
_RANKING = ("consultas.ver_ranking", "consultas.ver_mi_ranking")
_CAJA = ("administracion.ver_caja",)  # /administracion/caja and /administracion/bancos (App.jsx:237,239)
_RK = "/api/consultas/ranking"
_CJ = "/api/administracion-caja"
_BC = "/api/administracion/bancos"
LECTURA.update(
    {
        "clientes": _resto("/api/clientes", "Clientes", "Customers with contact data, filterable", _CLIENTES),
        "cliente": _resto(
            "/api/clientes/{cust_id}",
            "Clientes",
            "One customer with contact data",
            _CLIENTES,
            drop_keys=("by",),  # who changed what still has to reach Odoo: a staff name
        ),
        "clientes_campos": _resto(
            "/api/clientes/campos-disponibles", "Clientes", "Fields of the customer export", _CLIENTES
        ),
        "clientes_provincias": _resto(
            "/api/clientes/filtros/provincias", "Clientes", "Provinces to filter customers", _CLIENTES
        ),
        "clientes_condiciones_fiscales": _resto(
            "/api/clientes/filtros/condiciones-fiscales", "Clientes", "Tax conditions to filter customers", _CLIENTES
        ),
        "clientes_sucursales": _resto(
            "/api/clientes/filtros/sucursales", "Clientes", "Branches to filter customers", _CLIENTES
        ),
        "clientes_vendedores": _resto(
            "/api/clientes/filtros/vendedores", "Clientes", "Salespeople to filter customers", _CLIENTES
        ),
        # backend and screen: the new-customer form behind clientes.crear (ClienteAltaModal).
        "clientes_alta_opciones": _resto(
            "/api/clientes/alta/opciones", "Clientes", "Options of the new-customer form", ("clientes.crear",)
        ),
        "clientes_alta_buscar": _resto(
            "/api/clientes/alta/buscar",
            "Clientes",
            "Customers with exactly this DNI/CUIT (stored copies, no live call)",
            ("clientes.crear",),
        ),
        "clientes_vendedores_asignables": _resto(
            "/api/clientes/asignacion/vendedores",
            "Clientes",
            "Salespeople a customer can be assigned to",
            ("clientes.asignar_vendedor",),
        ),
        "cuentas_corrientes_sucursales": _resto(
            "/api/cuentas-corrientes/sucursales", "Cuentas corrientes", "Branches with current accounts", _CTAS_CTES
        ),
        "cuentas_corrientes_proveedores": _resto(
            "/api/cuentas-corrientes/proveedores", "Cuentas corrientes", "Supplier balances", _CTAS_CTES
        ),
        "cuentas_corrientes_clientes": _resto(
            "/api/cuentas-corrientes/clientes", "Cuentas corrientes", "Customer balances", _CTAS_CTES
        ),
        "consultas_ranking": _resto(_RK, "Consultas", "Product ranking: sales, stock and its valuation", _RANKING),
        "consultas_ranking_stock_status": _resto(
            f"{_RK}/stock-status", "Consultas", "Freshness of the ranking's stock data", _RANKING
        ),
        # No screen calls /resumen (A1: the ranking screen's gate).
        "consultas_ranking_resumen": _resto(
            f"{_RK}/resumen", "Consultas", "Ranking grouped by brand, category or PM", _RANKING
        ),
        "consultas_ranking_kpis": _resto(f"{_RK}/kpis", "Consultas", "Ranking totals (capital, dead stock)", _RANKING),
        "consultas_ranking_facets": _resto(f"{_RK}/facets", "Consultas", "Ranking filter values", _RANKING),
        # backend: administracion.ver_caja in each handler; tipo-documentos and documentos have no screen (A1).
        "caja_cajas": _resto(f"{_CJ}/cajas", "Caja", "Cash boxes", _CAJA),
        "caja": _resto(f"{_CJ}/cajas/{{caja_id}}", "Caja", "One cash box", _CAJA),
        "caja_movimientos": _resto(f"{_CJ}/cajas/{{caja_id}}/movimientos", "Caja", "Movements of a cash box", _CAJA),
        "caja_categorias": _resto(f"{_CJ}/categorias", "Caja", "Cash movement categories", _CAJA),
        "caja_tipo_documentos": _resto(f"{_CJ}/tipo-documentos", "Caja", "Document types of cash movements", _CAJA),
        "caja_movimiento_documentos": _resto(
            f"{_CJ}/movimientos/{{mov_id}}/documentos", "Caja", "Documents attached to a cash movement", _CAJA
        ),
        "caja_tags": _resto(f"{_CJ}/tags", "Caja", "Cash movement tags", _CAJA),
        "bancos": _resto(_BC, "Bancos", "The companies' bank accounts", _CAJA),
        "banco": _resto(f"{_BC}/{{banco_id}}", "Bancos", "One bank account", _CAJA),
        "banco_movimientos": _resto(f"{_BC}/{{banco_id}}/movimientos", "Bancos", "Movements of a bank account", _CAJA),
    }
)


# Slice D: RMA, claims, seriales, ml-ads and ml-bot (owner 2026-12-16: "exactly what the web shows the same user, same
# gates, page_size <=50"). Each entry takes the gate of the screen that calls it (App.jsx) plus the tab's own gate;
# a GET no screen reads takes its module's screen (A1). Staff names are dropped as in C2 (owner: "default: drop");
# customer data stays as the web shows it. Lists the endpoint does not page are paged by the MCP (slice_rows).
_RMA = ("rma.ver",)  # /rma (App.jsx:209), /claims (App.jsx:211)
_RMA_GESTIONAR = ("rma.gestionar",)  # Envíos proveedor/cliente tabs and the suppliers panel (Rma.jsx:234,243)
_RMA_STAFF = ("creado_por_nombre", "usuario_nombre", "borrar_revisado_por_nombre")
# /ml-ads-aportes is gated by its own permission ml_ads.ver (owner 21/12) and every tab ml_metricas.ver_ganancia, the
# router's own gates. The ads money (cost_api, cost_net) is ad spend, which that tab shows: no cost strip.
_ADS = ("ml_ads.ver",)
_ADS_TAB = ("ml_metricas.ver_ganancia",)
# ML Ads > Cupones: its own permission (owner 21/12), the coupon reads' gate. The endpoint also needs either the TP-Link
# lock (tplink.solo) or all of ML Ads (ml_ads.ver + ver_ganancia); a gate here can only say any-of or all-of, so that
# rule stays the endpoint's: its 403 reaches the assistant as "Sin permiso", like every other refusal.
_ADS_CUPONES = ("ml_ads.ver_cupones",)
_ADS_STAFF = ("loaded_by", "edited_by")  # contributions (and campaigns, which embed them)
_BOT = ("ml_bot.ver",)  # /ml-preguntas (App.jsx:212); each tab adds its gate (MLQuestions.jsx:371-378)
_TRAZA = ("traza.ver",)  # /traza (App.jsx:218)
_CD = ("rma.control_deposito",)  # /control-deposito (App.jsx:210)
_RS = "/api/rma-seguimiento"
_MA = "/api/ml-ads"
_MB = "/api/ml-bot"
_TZ = "/api/seriales/traza"


def _d(
    path: str,
    modulo: str,
    descripcion: str,
    permiso_ui: tuple[str, ...],
    requiere: tuple[str, ...] = (),
    *,
    drop_keys: tuple[str, ...] = (),
    slice_rows: str | None = None,
) -> Entrada:
    return Entrada(path, modulo, descripcion, permiso_ui, requiere=requiere, drop_keys=drop_keys, slice_rows=slice_rows)


def _ads(
    path: str, descripcion: str, slice_rows: str | None = None, drop_keys: tuple[str, ...] = _ADS_STAFF
) -> Entrada:
    return _d(
        f"{_MA}{path}",
        "ML Ads",
        descripcion,
        _ADS,
        _ADS_TAB,
        drop_keys=drop_keys,
        slice_rows=slice_rows,
    )


def _rma(path: str, descripcion: str, requiere: tuple[str, ...] = (), slice_rows: str | None = None) -> Entrada:
    return _d(f"{_RS}{path}", "RMA", descripcion, _RMA, requiere, drop_keys=_RMA_STAFF, slice_rows=slice_rows)


LECTURA.update(
    {
        # Claims (/claims). One claim's detail calls MercadoLibre live: excluded (tools.EXCLUDED_ROUTES).
        "claims": _d("/api/claims-dashboard", "Claims", "MercadoLibre claims with their RMA case, filterable", _RMA),
        "claims_stats": _d("/api/claims-dashboard/stats", "Claims", "Claim counters by stage, type and category", _RMA),
        # RMA (/rma). The case list and detail show the customer's name and DNI; the web shows the RMA costs to
        # rma.ver (productos/buscar docstring: "RMA tiene que ver los costos"), so there is no cost strip.
        "rma_casos": _rma("", "RMA cases with customer, state and items, filterable"),
        "rma_caso": _rma("/{caso_id}", "One RMA case with its items"),
        "rma_caso_historial": _rma(
            "/{caso_id}/historial",
            "State history of one RMA case",
            slice_rows="",  # a bare list, no limit
        ),
        "rma_opciones": _rma("/opciones", "RMA dropdown options (states, reasons)"),
        "rma_opciones_categorias": _rma(
            "/opciones/categorias", "Categories of the RMA options", requiere=("rma.admin_opciones",)
        ),
        "rma_depositos": _rma("/depositos", "Warehouses an RMA item can be in"),
        "rma_productos_buscar": _rma("/productos/buscar", "Products for an RMA item, with cost (as the RMA form)"),
        "rma_para_borrar": _rma("/para-borrar", "Operations with RMA cases to delete", slice_rows="items"),
        "rma_stats_resumen": _rma("/stats/resumen", "RMA counters"),
        "rma_stats_detallado": _rma("/stats/detallado", "RMA metrics by supplier, brand and reason"),
        "rma_stats_drill_down": _rma(
            "/stats/drill-down", "Units behind one RMA metric, with their timeline", slice_rows="equipos"
        ),
        "rma_envios_proveedor_pendientes": _rma(
            "/envios-proveedor/pendientes", "Items to ship to suppliers, by supplier", _RMA_GESTIONAR, slice_rows=""
        ),
        "rma_envios_cliente_pendientes": _rma(
            "/envios-cliente/pendientes",
            "Items to ship back to customers, with the customer's contact data",
            _RMA_GESTIONAR,
            slice_rows="",
        ),
        # The ModalRma supplier picker reads this list too (ProveedorAutocomplete.jsx:52, rma.ver).
        "rma_proveedores": _d("/api/rma-proveedores", "RMA", "RMA suppliers with their contact data", _RMA),
        "rma_proveedor": _d("/api/rma-proveedores/{proveedor_id}", "RMA", "One RMA supplier", _RMA),
        # Control depósito: the scanners are user ids, no names.
        "rma_control_deposito": _d(
            "/api/rma-control-deposito/",
            "RMA",
            "Control depósito items, filterable (ver_viejos adds the old backlog)",
            _CD,
        ),
        "rma_control_deposito_stats": _d("/api/rma-control-deposito/stats", "RMA", "Control depósito counters", _CD),
        # Traza (/traza). By serial and by ML order call MercadoLibre live: excluded (tools.EXCLUDED_ROUTES).
        "traza_cliente": _d(f"{_TZ}/cliente/{{cust_id}}", "Traza", "A customer's sales, orders and RMAs", _TRAZA),
        "traza_cliente_dni": _d(
            f"{_TZ}/cliente-dni/{{taxnumber}}", "Traza", "A customer's sales, orders and RMAs, by DNI/CUIT", _TRAZA
        ),
        "traza_cliente_ml": _d(
            f"{_TZ}/cliente-ml/{{nickname}}", "Traza", "A customer's sales, orders and RMAs, by ML nickname", _TRAZA
        ),
        "traza_factura": _d(f"{_TZ}/factura", "Traza", "Serials and RMAs of one invoice", _TRAZA),
        "traza_factura_detalle": _d(
            f"{_TZ}/factura-detalle/{{ct_transaction}}", "Traza", "Lines of one invoice", _TRAZA
        ),
        # ML Ads (/ml-ads-aportes). by-mla, by-product, account-level and cupones/campanias have no screen (A1).
        "ml_ads_by_mla": _ads("/by-mla", "Ads spend and sales per publication", slice_rows="items"),
        "ml_ads_by_product": _ads("/by-product", "Ads spend and sales per product", slice_rows="products"),
        "ml_ads_account_level": _ads("/account-level", "Account-level ads spend (display, brand)"),
        "ml_ads_display": _ads("/display", "Display ads campaigns with their daily spend", slice_rows="campaigns"),
        "ml_ads_cupones": _d(f"{_MA}/cupones", "ML Ads", "Coupon campaigns grouped", _ADS_CUPONES, slice_rows="grupos"),
        "ml_ads_cupones_campanias": _d(
            f"{_MA}/cupones/campanias", "ML Ads", "Coupon campaigns", _ADS_CUPONES, slice_rows="campaigns"
        ),
        "ml_ads_cupones_pagados_ml": _d(
            f"{_MA}/cupones/pagados-ml", "ML Ads", "Sales whose coupon MercadoLibre paid, per store", _ADS_CUPONES
        ),
        "ml_ads_campaigns": _ads("/campaigns", "Ads campaigns with their brand contributions", slice_rows="campaigns"),
        "ml_ads_contributions": _ads("/contributions", "Brand contributions to ads", slice_rows="contributions"),
        "ml_ads_contribution_history": _ads(
            "/contributions/{contribution_id}/history",
            "Change history of one contribution",
            slice_rows="events",
            drop_keys=("user",),  # who made each change: only here is "user" a staff name
        ),
        "ml_ads_contribution_preview": _ads("/contributions/preview", "What a contribution would cover (no write)"),
        # ML bot (/ml-preguntas). The bot staff appear as user ids only; buyers as the web shows them.
        "ml_bot_preguntas": _d(f"{_MB}/questions", "ML preguntas", "Buyer questions and the bot's answers", _BOT),
        "ml_bot_fallback_counts": _d(
            f"{_MB}/questions/fallback-reason-counts", "ML preguntas", "Why questions fell back to a human", _BOT
        ),
        "ml_bot_buyer_history": _d(
            f"{_MB}/questions/{{question_id}}/buyer-history", "ML preguntas", "The buyer's other questions", _BOT
        ),
        "ml_bot_status": _d(f"{_MB}/status", "ML preguntas", "Bot status", _BOT),
        "ml_bot_mensajes": _d(f"{_MB}/messages", "ML preguntas", "Post-sale messages", _BOT, ("ml_bot.messages.ver",)),
        "ml_bot_mensajes_contexto": _d(
            f"{_MB}/messages/order-context",
            "ML preguntas",
            "Orders behind message packs",
            _BOT,
            ("ml_bot.messages.ver",),
        ),
        "ml_bot_ejemplos": _d(
            f"{_MB}/examples",
            "ML preguntas",
            "Example answers the bot learns from",
            _BOT,
            ("ml_bot.config",),
            slice_rows="examples",
        ),
        "ml_bot_pendientes": _d(
            f"{_MB}/admin-pending", "ML preguntas", "Billing data requests pending", _BOT, ("ml_bot.admin_pending.ver",)
        ),
        "ml_bot_pendiente": _d(
            f"{_MB}/admin-pending/{{request_id}}",
            "ML preguntas",
            "One billing data request",
            _BOT,
            ("ml_bot.admin_pending.ver",),
        ),
    }
)


def codigos() -> frozenset[str]:
    """Every screen permission the allowlist names, plus the cost one: what a call needs to know about the user."""
    return frozenset(c for e in LECTURA.values() for c in (*e.permiso_ui, *e.requiere, e.permiso_costos))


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


def _con_fijos(lector: tools.BuiltTool, fijos: tuple[tuple[str, Any], ...]) -> tools.BuiltTool:
    if not fijos:
        return lector
    schema = copy.deepcopy(lector.input_schema)
    for nombre, valor in fijos:
        schema["properties"][nombre] = {"const": valor, "description": "Fixed by the MCP."}
    return dataclasses.replace(lector, input_schema=schema, validator=Draft202012Validator(schema))


def build(openapi: dict[str, Any]) -> dict[str, LecturaTool]:
    lectores = {
        clave: _con_fijos(
            tools.build_tool(
                openapi,
                tools.ToolSpec(
                    clave,
                    e.path,
                    clave,
                    e.descripcion,
                    strip_costs=e.strip_costs,
                    drop_keys=e.drop_keys,
                    slice_rows=e.slice_rows,
                ),
            ),
            e.fijos,
        )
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
                "buscar": {
                    "type": "string",
                    "maxLength": 100,
                    "description": "Matches any word in the key, module or description; ignores accents and case.",
                },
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


def _search_text(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


def _search_matches(query: str, words: set[str], text: str) -> bool:
    text = _search_text(text)
    return query in text or not words.isdisjoint(re.findall(r"[^\W_]+", text))


async def run(tool: LecturaTool, arguments: dict[str, Any], username: str, permisos: frozenset[str]) -> Any:
    """`permisos`: the codes of `codigos()` the user holds (resolved fresh by the runtime)."""
    args = _valida(tool, arguments)
    if tool.spec.name == CATALOGO:
        modulo, buscar = args.get("modulo"), _search_text(args.get("buscar") or "").strip()
        words = set(re.findall(r"[^\W_]+", buscar))
        filas = [
            {
                "endpoint": clave,
                "modulo": e.modulo,
                "descripcion": e.descripcion,
                "parametros": tool.lectores[clave].input_schema,
            }
            for clave, e in sorted(LECTURA.items())
            if clave in tool.lectores
            and e.abre(permisos)
            and (not modulo or e.modulo == modulo)
            and (not buscar or _search_matches(buscar, words, f"{clave} {e.modulo} {e.descripcion}"))
        ]
        return tools.fit({"endpoints": filas, "total": len(filas)})
    clave = args["endpoint"]
    entrada, lector = LECTURA.get(clave), tool.lectores.get(clave)
    if entrada is None or lector is None:
        raise tools.ToolCallError(f"Argumentos inválidos: consulta desconocida '{clave}'; usá {CATALOGO}")
    if not entrada.abre(permisos):
        pide = " o ".join(entrada.permiso_ui) + "".join(f" y {c}" for c in entrada.requiere)
        raise tools.ToolCallError(f"Sin permiso: esta consulta es de una pantalla que pide {pide}", status="denied")
    argumentos = {**dict(entrada.fijos), **(args.get("argumentos") or {})}
    resultado = await tools.run_tool(lector, argumentos, username, entrada.permiso_costos in permisos)
    if clave == "rrhh_cumpleanos":
        # Same rule as the badge: no legajo, birth year, age or area leaves through the MCP. The endpoint returns a
        # list; a cut answer comes back as {"items": [...], "truncated": True}.
        filas = resultado.get("items", []) if isinstance(resultado, dict) else resultado
        minimo = {
            "empleados": [{campo: fila[campo] for campo in ("nombre", "apellido", "dia", "mes")} for fila in filas]
        }
        if isinstance(resultado, dict) and resultado.get("truncated"):
            minimo["truncated"] = True
        return minimo
    if clave == "rrhh_cumpleanos_hoy":
        # The backing response contains private fields not shown by the badge. Never return raw rows.
        minimo = {
            "empleados": [
                {campo: empleado[campo] for campo in ("nombre", "apellido", "dia")}
                for empleado in resultado["empleados"]
            ]
        }
        if resultado.get("truncated"):
            minimo["truncated"] = True
        return minimo
    return resultado
