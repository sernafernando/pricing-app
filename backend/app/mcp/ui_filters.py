"""Every filter of each screen, by the name the user sees, and the MCP argument that carries it (L10).

`tests/mcp/test_mcp_parity.py` checks it both ways: every argument listed here exists on its tool, and every
argument a tool takes is either a screen filter listed here or a non-filter argument with its reason. A filter
added to an endpoint therefore fails the test until it is mapped here. The PR's checklist table is built from it
(`checklist_markdown`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Arguments that are not filters of a screen, valid on any tool.
NOT_FILTERS: dict[str, str] = {
    "limit": "paging",
    "offset": "paging",
    "page": "paging",
    "page_size": "paging",
    "cursor": "paging",
}

TIENDA_PUBML = ("Tienda (tiendas oficiales; Sin tienda = `none`)", "tiendas")
TIENDA_ML = ("Tienda ML (tiendas oficiales; Sin tienda = `sin_tienda`)", "stores")

# Publicaciones ML: the filter bar and panels every view shares (`filter_query`).
PUBML_COMMON: tuple[tuple[str, str], ...] = (
    ("Búsqueda", "q"),
    ("Estado", "estado"),
    ("Estado (excluir)", "estado_excluir"),
    ("Tipo", "tipo"),
    ("Tipo (excluir)", "tipo_excluir"),
    ("Vínculo", "vinculo"),
    ("Stock", "stock"),
    TIENDA_PUBML,
    ("Promo aplicada (con / sin)", "promo_aplicada"),
    ("Promo: tipos", "promo_tipos"),
    ("Promo: estado", "promo_estado"),
    ("Con promo aplicada", "con_promo_aplicada"),
    ("Con promo sin aplicar", "con_promo_sin_aplicar"),
    ("PxQ", "con_pxq"),
    ("Hay mejores ofertas", "hay_mejores_ofertas"),
    ("Hay mejores excluido", "hay_mejores_excluido"),
    ("Marca", "marcas"),
    ("Categoría", "categorias"),
    ("Subcategoría", "subcategorias"),
    ("PM", "pms"),
    ("PM (nodo del Agrupado)", "pm_grupo"),
    ("Producto (hoja del Agrupado)", "producto"),
    ("Sin producto (hoja del Agrupado)", "sin_producto"),
    ("Familia", "familia"),
    ("Capa de color", "equipo_id"),
    ("Color", "colores"),
    ("Color por producto (vista Producto)", "color_por_producto"),
    ("Oferta por producto (vista Producto)", "oferta_por_producto"),
    ("Con rebate", "con_rebate"),
    ("Con oferta", "con_oferta"),
    ("Con web transferencia", "con_web_transf"),
    ("TN con descuento", "tn_con_descuento"),
    ("TN sin descuento", "tn_sin_descuento"),
    ("TN no publicado", "tn_no_publicado"),
    ("Out of cards", "out_of_cards"),
    ("Con precio", "con_precio"),
    ("Altas en el ERP (últimos 7 días)", "nuevos_ultimos_7_dias"),
    ("Ingresos (nuevos ingresos / reingresos)", "ingreso"),
    ("Ingresos: período en días", "ingreso_dias"),
    ("Estado MLA", "estado_mla"),
    ("Sin MLA (vista Producto)", "con_mla"),
    ("Markup clásica positivo", "markup_clasica_positivo"),
    ("Markup rebate positivo", "markup_rebate_positivo"),
    ("Markup oferta positivo", "markup_oferta_positivo"),
    ("Markup web transferencia positivo", "markup_web_transf_positivo"),
    ("Auditoría: usuario", "audit_usuarios"),
    ("Auditoría: tipo de acción", "audit_tipos_accion"),
    ("Auditoría: desde", "audit_fecha_desde"),
    ("Auditoría: hasta", "audit_fecha_hasta"),
    ("Último evento", "evento"),
    ("Último evento desde", "evento_desde"),
)
PUBML_MARKUP_RANGE = (
    ("Markup negativo", "markup_neg"),
    ("Markup mínimo", "markup_min"),
    ("Markup máximo", "markup_max"),
)
PUBML_COSTOS_TP = (("Costos TP", "costos_tp"),)
PUBML_SORT = (("Orden (columna)", "orden"), ("Orden (dirección)", "dir"))
PUBML_ADS = {
    "restar_publicidad": "declared by the endpoint, the screen does not send it (exposed anyway)",
    "ads_desde": "declared by the endpoint, the screen does not send it (exposed anyway)",
    "ads_hasta": "declared by the endpoint, the screen does not send it (exposed anyway)",
}

# Métricas ML: the board filters (`board_filter` / `board_filter_tp`).
METRICAS_COMMON: tuple[tuple[str, str], ...] = (
    ("Período: desde", "date_from"),
    ("Período: hasta", "date_to"),
    ("Comparar con", "comparar_con"),
    ("Agrupar por", "group_by"),
    ("Dimensión", "dimension"),
    ("Búsqueda", "q"),
    ("Marca", "marcas"),
    ("Categoría", "categorias"),
    ("Subcategoría", "subcategorias"),
    ("PM", "pms"),
    TIENDA_ML,
    ("Estado de publicación", "pub_status"),
    ("Estado de publicación (excluir)", "pub_status_exclude"),
    ("Tipo de publicación", "pub_type"),
    ("Tipo de publicación (excluir)", "pub_type_exclude"),
    ("Stock", "stock"),
    ("Stock (excluir)", "stock_exclude"),
    ("Ageing", "ageing"),
    ("Ageing (excluir)", "ageing_exclude"),
    ("Alertas", "alerts"),
    ("Solo con ventas", "solo_con_ventas"),
    ("Canal (ML / por fuera / todo)", "canal"),
    ("Costo", "costo"),
    ("Empresa", "empresas"),
    ("Vendedor", "vendedores"),
    ("Publicidad", "publicidad"),
    ("Restar publicidad", "restar_publicidad"),
    ("Costos TP", "costos_tp"),
    ("Promo aplicada (con / sin; Auditoría de stock)", "promo_aplicada"),
    ("Ocultar sin stock (Auditoría de stock)", "ocultar_sin_stock"),
    ("Stock según la fila de la Auditoría de stock", "stock_by_row"),
    ("Contar los productos con stock, esté donde esté", "stock_anywhere_count"),
    ("Por fuera según la publicación (Auditoría de stock)", "fuera_by_publication"),
    ("Orden (columna)", "sort"),
    ("Orden (dirección)", "sort_dir"),
)

# Reportes › Mercado: the search form.
MERCADO: tuple[tuple[str, str], ...] = (("Título", "titulo"), ("Marca", "marca"), ("Categoría", "categoria"))


@dataclass(frozen=True)
class ToolFilters:
    screen: str
    filters: tuple[tuple[str, str], ...] = ()
    # Arguments of this tool that are not screen filters, with the reason (on top of NOT_FILTERS).
    other: dict[str, str] = field(default_factory=dict)
    has_tienda: bool = False


UI_FILTERS: dict[str, ToolFilters] = {
    # Publicaciones ML
    "pubml_items": ToolFilters(
        "Publicaciones ML › Publicación / Precios",
        PUBML_COMMON + PUBML_MARKUP_RANGE + PUBML_SORT + PUBML_COSTOS_TP,
        {
            **PUBML_ADS,
            "facets": "the list asks for its own facet counts",
            "desglose_envio": "adds each row's 7d / 30d units by ERP and Full (the Auditoría de stock's publications)",
            "date_from": "sales period of each row's figures (the Auditoría de stock's publications), not a filter",
            "date_to": "sales period of each row's figures (the Auditoría de stock's publications), not a filter",
        },
        has_tienda=True,
    ),
    "pubml_products": ToolFilters("Publicaciones ML › Producto", PUBML_COMMON + PUBML_SORT, has_tienda=True),
    "pubml_groups": ToolFilters(
        "Publicaciones ML › Agrupado",
        PUBML_COMMON
        + (("Agrupar por", "dimension"), ("Con familias", "familias"), ("Nodo abierto", "path"))
        + PUBML_COSTOS_TP,
        PUBML_ADS,
        has_tienda=True,
    ),
    "pubml_kpis": ToolFilters(
        "Publicaciones ML › KPIs",
        PUBML_COMMON + (("Período (días)", "periodo"),),
        {
            "desde": "declared by the endpoint, the KPI strip only sends `periodo` (exposed anyway)",
            "hasta": "declared by the endpoint, the KPI strip only sends `periodo` (exposed anyway)",
            "comparar_con": "declared by the endpoint, the KPI strip only sends `periodo` (exposed anyway)",
        },
        has_tienda=True,
    ),
    "pubml_stats": ToolFilters(
        "Publicaciones ML › tarjetas",
        PUBML_COMMON + (("Tarjetas sin MLA (vista Producto)", "tarjetas_sin_mla"),),
        has_tienda=True,
    ),
    "pubml_stock_audit": ToolFilters(
        "Reportes › Auditoría de stock",
        PUBML_COMMON
        + PUBML_SORT
        + (
            ("Ver por (Marca / Categoría / Producto)", "nivel"),
            ("Marca abierta (drill)", "grupo_marca"),
            ("Categoría abierta (drill)", "grupo_categoria"),
            ("Canal (ML / Por fuera / Todo): solo las columnas de ventas", "canal"),
            ("Stock (nombre anterior: Ocultar sin stock)", "ocultar_sin_stock"),
            ("Stock (Con stock / Sin stock / Sin dato / Con stock, esté donde esté)", "product_stock"),
            ("Stock (excluir)", "product_stock_exclude"),
            ("Solo con ventas", "solo_con_ventas"),
            ("Ageing", "ageing"),
            ("Ageing (excluir)", "ageing_exclude"),
            ("Alertas", "alerts"),
            ("Comparar con", "comparar_con"),
            ("Publicidad", "publicidad"),
            ("Costos TP", "costos_tp"),
            ("Costo (ventas por fuera)", "costo"),
            ("Empresa", "empresas"),
            ("Vendedor", "vendedores"),
            ("Con IVA (Por fuera)", "con_iva"),
            ("Buscar en la tabla", "find"),
            ("Período de las ventas: desde", "date_from"),
            ("Período de las ventas: hasta", "date_to"),
        ),
        has_tienda=True,
    ),
    "pubml_rotacion": ToolFilters(
        "Métricas ML › columnas Cobertura / Veces 30D a hoy",
        other={"item_ids": "the products of the rows on screen, not a filter: the board asks for the rows it shows"},
    ),
    "pubml_mejores_ofertas_count": ToolFilters("Publicaciones ML › badge mejores ofertas (tienda fija del servidor)"),
    "pubml_mejores_ofertas_por_pm": ToolFilters("Publicaciones ML › mejores ofertas por PM (tienda fija del servidor)"),
    "pubml_item": ToolFilters(
        "Publicaciones ML › panel de la publicación", (("Publicación", "item_id"),) + PUBML_COSTOS_TP
    ),
    "pubml_item_variations": ToolFilters(
        "Publicaciones ML › panel › Variaciones", (("Publicación", "item_id"),) + PUBML_COSTOS_TP, PUBML_ADS
    ),
    "pubml_item_events": ToolFilters("Publicaciones ML › panel › Eventos", (("Publicación", "item_id"),)),
    "pubml_item_history": ToolFilters(
        "Publicaciones ML › panel › Historial", (("Publicación", "item_id"), ("Cambios técnicos", "tecnicos"))
    ),
    "pubml_product_envio": ToolFilters(
        "Publicaciones ML › panel › Envío",
        (("Publicación", "item_id"), ("Período: desde", "date_from"), ("Período: hasta", "date_to")),
    ),
    "pubml_item_product_links": ToolFilters("Publicaciones ML › panel › Vínculos", (("Publicación", "item_id"),)),
    "pubml_product_links": ToolFilters("Publicaciones ML › Vínculos", (("Clase de vínculo", "class"),)),
    "pubml_product_links_coverage": ToolFilters("Publicaciones ML › Vínculos › cobertura", (("Muestras", "samples"),)),
    "pubml_status": ToolFilters("Publicaciones ML › estado de la sincronización"),
    "pubml_settings": ToolFilters("Publicaciones ML › configuración"),
    "pubml_repair_runs": ToolFilters(
        "Publicaciones ML › Reparaciones",
        (("Tipo de trabajo", "job_type"), ("Estado", "status"), ("Desde", "desde"), ("Hasta", "hasta")),
    ),
    "pubml_repair_run": ToolFilters(
        "Publicaciones ML › Reparaciones › corrida",
        (("Corrida", "run_id"), ("Acción", "action"), ("Detalle", "detail")),
    ),
    "pubml_repair_events": ToolFilters("Publicaciones ML › Reparaciones › eventos", (("Publicación", "mla_id"),)),
    # Promos
    "promos_list": ToolFilters("Promociones (sin filtros en la app)"),
    "promos_promotion_items": ToolFilters(
        "Promociones › ítems de una promoción",
        (("Promoción", "promotion_id"), ("Tipo de promoción", "promotion_type")),
    ),
    "promos_item": ToolFilters(
        "Publicaciones ML › panel › Promociones",
        (
            ("Publicación", "mla_id"),
            ("Filtro de tipos (pestaña Promociones)", "promotion_types"),
            ("Filtro de nombres por tipo (pestaña Promociones)", "promotion_names"),
        )
        + PUBML_COSTOS_TP,
    ),
    "promos_item_markup": ToolFilters(
        "Publicaciones ML › panel › Promociones › markup para un precio",
        (("Publicación", "mla_id"), ("Precio", "price")) + PUBML_COSTOS_TP,
    ),
    "promos_item_confirmacion_ml": ToolFilters(
        "Publicaciones ML › panel › Promociones › confirmación ML", (("Publicación", "mla_id"),)
    ),
    "promos_item_hay_mejores_criterios": ToolFilters(
        "Publicaciones ML › panel › Promociones › criterios hay mejores", (("Publicación", "mla_id"),)
    ),
    "catalogo_competencia": ToolFilters(
        "Publicaciones ML › panel › Competencia", (("Publicación", "mla_id"),) + PUBML_COSTOS_TP
    ),
    "promos_publicaciones": ToolFilters(
        "Promos por publicación (filtros de Publicaciones ML)",
        PUBML_COMMON + PUBML_MARKUP_RANGE + PUBML_SORT + PUBML_COSTOS_TP + (("PM por nombre", "pm"),),
        {
            **PUBML_ADS,
            "facets": "the list asks for its own facet counts",
            "desglose_envio": "adds each row's 7d / 30d units by ERP and Full (the Auditoría de stock's publications)",
            "date_from": "sales period of each row's figures (the Auditoría de stock's publications), not a filter",
            "date_to": "sales period of each row's figures (the Auditoría de stock's publications), not a filter",
        },
        has_tienda=True,
    ),
    # Productos
    "producto_detalle": ToolFilters("Productos › detalle", (("Producto", "item_id"),)),
    "productos_precios_listas": ToolFilters(
        "Productos › precios por lista",
        (("Búsqueda", "search"), ("Categoría", "categoria"), ("Marca", "marca"), ("Con stock", "con_stock")),
    ),
    # Métricas ML
    "metricas_board": ToolFilters("Métricas ML › tablero", METRICAS_COMMON, has_tienda=True),
    "metricas_board_publications": ToolFilters(
        "Métricas ML › tablero › publicaciones de un producto",
        (("Producto", "product_item_id"),) + METRICAS_COMMON,
        has_tienda=True,
    ),
    "metricas_board_envios": ToolFilters("Métricas ML › Envíos", METRICAS_COMMON, has_tienda=True),
    "metricas_board_ranking_marcas": ToolFilters(
        "Métricas ML › Ranking de marcas",
        METRICAS_COMMON,
        has_tienda=True,
        other={"only_rows": "the same rows without the KPIs and counts: shorter answer, never fewer brands"},
    ),
    "metricas_board_vendedores": ToolFilters(
        "Métricas › Por fuera › Vista Por vendedor", METRICAS_COMMON, has_tienda=True
    ),
    "metricas_board_clientes": ToolFilters(
        "Métricas › Por fuera › Vista Clientes", METRICAS_COMMON + (("Mis clientes", "mios"),), has_tienda=True
    ),
    "metricas_board_cliente_compras": ToolFilters(
        "Métricas › Por fuera › Vista Clientes › ficha del cliente",
        METRICAS_COMMON + (("Cliente", "cliente"),),
        has_tienda=True,
    ),
    "metricas_board_cliente_llamadas": ToolFilters(
        "Métricas › Por fuera › Vista Clientes › ficha del cliente › Llamadas y último contacto",
        METRICAS_COMMON + (("Cliente", "cliente"),),
        has_tienda=True,
    ),
    "metricas_board_group_nodes": ToolFilters(
        "Métricas ML › tablero agrupado", METRICAS_COMMON + (("Nodo abierto", "path"),), has_tienda=True
    ),
    # Ventas
    "ventas_ml": ToolFilters(
        "Ventas ML",
        (
            ("Estado de operación", "operation_status"),
            ("Estado de la mercadería", "goods_status"),
            ("Período: desde", "date_from"),
            ("Período: hasta", "date_to"),
            ("Búsqueda", "q"),
            ("Marca", "marcas"),
            ("Categoría", "categorias"),
            ("Subcategoría", "subcategorias"),
            ("PM", "pms"),
            TIENDA_ML,
            ("A revisar", "include_unknown"),
            ("En disputa", "include_in_dispute"),
            ("Mixta", "include_mixed"),
            ("Provisorio", "include_provisional"),
            ("Canceladas", "include_cancelled"),
            ("Solo con alertas", "only_alerts"),
        ),
        {
            "sort": "declared by the endpoint, the screen has no sort control (exposed anyway)",
            "sold_month": "declared by the endpoint for other callers (exposed anyway)",
        },
        has_tienda=True,
    ),
    "venta_ml": ToolFilters("Ventas ML › operación", (("Operación", "order_id"),)),
    "ventas_por_fuera": ToolFilters(
        "Ventas por fuera › operaciones",
        (("Desde", "desde"), ("Hasta", "hasta"), ("Empresa", "empresa"), ("Vendedor", "vendedor")),
    ),
    "ventas_fuera_cargas": ToolFilters(
        "Ventas por fuera › cargas de PDF",
        (("Días", "dias"), ("Empresa", "empresa"), ("Vendedor", "vendedor")),
    ),
    "crm_etapas": ToolFilters("CRM › Pipeline › Etapas", ()),
    "crm_oportunidades": ToolFilters(
        "CRM › Pipeline",
        (
            ("Vendedor", "usuario_id"),
            ("Etapa", "etapa_id"),
            ("Estado", "resultado"),
            ("Mes", "mes"),
            ("Cliente", "cust_id"),
        ),
    ),
    "crm_oportunidad": ToolFilters("CRM › Pipeline › oportunidad", (("Oportunidad", "oportunidad_id"),)),
    "crm_llamadas": ToolFilters(
        "CRM › Llamadas",
        (
            ("Desde", "desde"),
            ("Hasta", "hasta"),
            ("Cliente o número", "q"),
            ("Dirección", "direccion"),
            ("Quién", "quien"),
            ("Resultado", "resultado"),
            ("Tiempo hablado", "minimo_seg"),
            ("Con grabación", "grabada"),
        ),
        other={"orden": "the sorted column", "descendente": "the sort direction"},
    ),
    "crm_pipeline_metricas": ToolFilters(
        "CRM › Pipeline › Métricas", (("Desde", "desde"), ("Hasta", "hasta"), ("Vendedor", "usuario_id"))
    ),
    "crm_actividad": ToolFilters(
        "CRM › Actividad diaria",
        (("Desde", "desde"), ("Hasta", "hasta"), ("Vendedor", "usuario_id")),
    ),
    "crm_actividad_dia": ToolFilters(
        "CRM › Actividad diaria › mi día", (("Fecha", "fecha"), ("Vendedor", "usuario_id"))
    ),
    "pms": ToolFilters("Selector de PM", (("Solo PMs con marcas", "solo_con_marcas"),)),
    "rrhh_unificacion": ToolFilters("RRHH › Empleados › legajo › Unificación", (("Legajo", "empleado_id"),)),
    "rrhh_unificacion_opciones": ToolFilters("RRHH › Empleados › legajo › Unificación (selectores)"),
    # Mercado (Nubimetrics); its "Actualizar" button is left out on purpose: it would spend the paid quota.
    "mercado_buscar": ToolFilters("Reportes › Mercado", MERCADO),
    "mercado_producto": ToolFilters(
        "Reportes › Mercado",
        MERCADO,
        other={
            "ean": "our product to find in the answer, not a filter of the search",
            "modelo": "our product to find in the answer, not a filter of the search",
        },
    ),
    "mercadopago_pendientes": ToolFilters("(no screen in Pricing: only this tool)"),
    "mercadopago_transferencias": ToolFilters(
        "(no screen in Pricing: only this tool)",
        other=dict.fromkeys(
            ("desde", "hasta", "sentido", "importe", "operacion"), "no screen to match: its own search"
        ),
    ),
}


def checklist_markdown(tool_names: list[str]) -> str:
    """The PR checklist: per tool, every filter of its screen, UI name -> MCP argument."""
    blocks = []
    for name in tool_names:
        entry = UI_FILTERS[name]
        rows = entry.filters or (("(no filters on this screen)", "—"),)
        lines = [
            f"<details><summary><code>{name}</code> · {entry.screen} · {len(entry.filters)} filters</summary>",
            "",
            "| UI filter | MCP argument | |",
            "|---|---|---|",
        ]
        lines += [f"| {label} | `{param}` | ✅ |" for label, param in rows]
        blocks.append("\n".join(lines + ["", "</details>"]))
    return "\n\n".join(blocks)
