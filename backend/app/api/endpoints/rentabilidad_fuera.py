"""
Endpoints para métricas de rentabilidad de ventas por fuera de MercadoLibre
Replica la funcionalidad de rentabilidad.py pero usando datos del ERP directamente
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import text, or_, func
from typing import FrozenSet, List, Optional
from datetime import date, datetime, timedelta
from pydantic import BaseModel

from app.core.database import get_db
from app.models.offset_ganancia import OFFSET_APLICA, OffsetGanancia
from app.models.offset_grupo_consumo import OffsetGrupoConsumo
from app.models.offset_individual_consumo import OffsetIndividualConsumo
from app.models.offset_grupo_filtro import OffsetGrupoFiltro
from app.models.usuario import Usuario
from app.api.deps import get_current_user, require_permiso
from app.api.endpoints._permisos_barrido import PERMISO_VENTAS_FUERA
from app.api.endpoints.ventas_fuera_ml import alcance_sm, figuras_ocultas, visibles, y_alcance
from app.services.marcas_visibles import filter_visible_brands
from app.services.ventas_fuera_gbp.borrado_en_gbp import metrica_presente
from app.services.offset_resumen_service import (
    fetch_resumenes_grupo,
    fetch_resumenes_individuales,
)

router = APIRouter(dependencies=[Depends(require_permiso(PERMISO_VENTAS_FUERA))])


# ============================================================================
# Schemas
# ============================================================================


class DesgloseMarca(BaseModel):
    """Desglose por marca dentro de una card"""

    marca: str
    monto_venta: float
    ganancia: float
    markup_promedio: float


class DesgloseOffset(BaseModel):
    """Desglose de un offset aplicado"""

    descripcion: str
    nivel: str  # marca, categoria, subcategoria, producto, grupo
    nombre_nivel: str
    tipo_offset: str  # monto_fijo, monto_por_unidad, porcentaje_costo
    monto: float


class CardRentabilidadFuera(BaseModel):
    """Card de rentabilidad para ventas fuera de ML"""

    nombre: str
    tipo: str  # marca, categoria, subcategoria, producto
    identificador: Optional[str] = None

    # Métricas. monto_venta and total_ventas cover every sale; costo, ganancia and markups only the sales with a
    # known cost (None when the card has none). ventas_sin_costo counts the sale lines without a cost.
    total_ventas: int
    monto_venta: float
    costo_total: Optional[float] = None
    ganancia: Optional[float] = None
    markup_promedio: Optional[float] = None
    ventas_sin_costo: int = 0

    # Offsets aplicados
    offset_total: float
    ganancia_con_offset: Optional[float] = None
    markup_con_offset: Optional[float] = None

    # Desglose de offsets aplicados
    desglose_offsets: Optional[List[DesgloseOffset]] = None

    # Desglose por marca (cuando hay múltiples marcas seleccionadas)
    desglose_marcas: Optional[List[DesgloseMarca]] = None


class RentabilidadFueraResponse(BaseModel):
    cards: List[CardRentabilidadFuera]
    totales: CardRentabilidadFuera
    filtros_aplicados: dict


class ProductoBusquedaFuera(BaseModel):
    """Producto encontrado en búsqueda"""

    item_id: int
    codigo: str
    descripcion: str
    marca: Optional[str] = None
    categoria: Optional[str] = None


# ============================================================================
# Constantes
# ============================================================================

# Mapeo de sd_id para PlusOrMinus
SD_VENTAS = [1, 4, 21, 56]
SD_DEVOLUCIONES = [3, 6, 23, 66]
SD_TODOS = SD_VENTAS + SD_DEVOLUCIONES

# df_id permitidos para ventas (facturas, NC, ND, etc.)
# Sucursal 45 (Grupo Gauss): 105, 106, 109, 111, 115, 116, 117, 118, 124
# Facturas en dólares: 103, 122, 124, 125, 126, 127
# Excluimos: 107, 110 (Remitos), 112 (Recibos), 113, 114 (TN), 129-132 (MercadoLibre)
DF_PERMITIDOS = [
    1,
    2,
    3,
    4,
    5,
    6,
    63,
    85,
    86,
    87,
    65,
    67,
    68,
    69,
    70,
    71,
    72,
    73,
    74,
    81,
    103,
    105,
    106,
    109,
    111,
    115,
    116,
    117,
    118,
    122,
    124,
    125,
    126,
    127,
]

# Exclusiones
CLIENTES_EXCLUIDOS = [11, 3900]
VENDEDORES_EXCLUIDOS_DEFAULT = [10, 11, 12]
ITEMS_EXCLUIDOS = [16, 460]


def get_vendedores_excluidos_str(db) -> str:
    """
    Obtiene los vendedores excluidos de la base de datos + los default.
    Retorna string para usar en SQL IN clause.
    """
    from app.models.vendedor_excluido import VendedorExcluido

    # Obtener de la BD
    excluidos_bd = db.query(VendedorExcluido.sm_id).all()
    excluidos_ids = {e.sm_id for e in excluidos_bd}

    # Combinar con los default
    todos_excluidos = excluidos_ids.union(set(VENDEDORES_EXCLUIDOS_DEFAULT))

    if not todos_excluidos:
        return "0"

    return ",".join(map(str, sorted(todos_excluidos)))


# ============================================================================
# Query base - Usa tabla de métricas pre-calculadas
# ============================================================================


def get_base_ventas_query(grupo_by: str, filtros_extra: str = "", vendedores_excluidos_str: str = "10,11,12") -> str:
    """
    Query base para obtener ventas agrupadas por el nivel especificado.
    Usa la tabla ventas_fuera_ml_metricas pre-calculada para consistencia con el dashboard.
    grupo_by puede ser: 'marca', 'categoria', 'subcategoria', 'producto'
    """

    if grupo_by == "marca":
        select_campos = "marca as nombre, marca as identificador"
        group_by = "marca"
        where_not_null = "marca IS NOT NULL"
    elif grupo_by == "categoria":
        select_campos = "categoria as nombre, categoria as identificador"
        group_by = "categoria"
        where_not_null = "categoria IS NOT NULL"
    elif grupo_by == "subcategoria":
        select_campos = "subcategoria as nombre, subcategoria as identificador"
        group_by = "subcategoria"
        where_not_null = "subcategoria IS NOT NULL"
    else:  # producto
        # Old sales keep the spaces GBP had: same product, one card (each card takes the product's whole offset).
        select_campos = "CONCAT(TRIM(codigo), ' - ', descripcion) as nombre, item_id::text as identificador"
        group_by = "item_id, TRIM(codigo), descripcion"
        where_not_null = "item_id IS NOT NULL"

    # A line whose cost is NULL (unknown, costo SI) or 0 (legacy unknown: a real cost is never 0) is "sin costo":
    # it counts in monto_venta, never in the cost figures (never COALESCE(costo, 0)).
    return f"""
    SELECT
        {select_campos},
        SUM(cantidad * signo) as total_ventas,
        SUM(monto_total * signo) as monto_venta,
        SUM(costo_total * signo) as costo_total,
        SUM(ganancia * signo) as ganancia,
        SUM(monto_total * signo) FILTER (WHERE costo_total <> 0) as monto_con_costo,
        SUM(costo_total * signo) FILTER (WHERE costo_total <> 0) as costo_con_costo,
        COUNT(*) FILTER (WHERE costo_total <> 0) as lineas_con_costo,
        COUNT(*) FILTER (WHERE costo_total IS NULL OR costo_total = 0) as ventas_sin_costo
    FROM ventas_fuera_ml_metricas
    WHERE fecha_venta BETWEEN :from_date AND :to_date
        AND agregado_no_cuadra_at IS NULL
        AND {where_not_null}
        {filtros_extra}
        AND {metrica_presente("ventas_fuera_ml_metricas")}
    GROUP BY {group_by}
    ORDER BY monto_venta DESC
    """


# ============================================================================
# Endpoints
# ============================================================================


@router.get("/rentabilidad-fuera", response_model=RentabilidadFueraResponse)
def obtener_rentabilidad_fuera(
    fecha_desde: date = Query(..., description="Fecha inicio del período"),
    fecha_hasta: date = Query(..., description="Fecha fin del período"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursal"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedor"),
    marcas: Optional[str] = Query(None, description="Marcas separadas por |"),
    categorias: Optional[str] = Query(None, description="Categorías separadas por |"),
    subcategorias: Optional[str] = Query(None, description="Subcategorías separadas por |"),
    productos: Optional[str] = Query(None, description="Item IDs separados por |"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    sm_alcance: Optional[int] = Depends(alcance_sm),
    ocultas: FrozenSet[str] = Depends(figuras_ocultas),
):
    """
    Obtiene métricas de rentabilidad para ventas fuera de ML agrupadas según los filtros.
    Los límites de offsets son ACUMULATIVOS con ventas ML.
    """
    # Parsear filtros (usar | como separador para evitar conflictos con comas en nombres)
    lista_marcas = [m.strip() for m in marcas.split("|")] if marcas else []
    lista_categorias = [c.strip() for c in categorias.split("|")] if categorias else []
    lista_subcategorias = [s.strip() for s in subcategorias.split("|")] if subcategorias else []
    lista_productos = [int(p.strip()) for p in productos.split("|") if p.strip().isdigit()] if productos else []

    # Determinar nivel de agrupación
    if lista_productos:
        nivel = "producto"
    elif lista_subcategorias:
        nivel = "producto"
    elif lista_marcas and lista_categorias:
        nivel = "subcategoria"
    elif lista_marcas:
        nivel = "categoria"
    elif lista_categorias:
        nivel = "marca"
    else:
        nivel = "marca"

    # Convertir fechas a datetime para comparaciones
    fecha_desde_dt = datetime.combine(fecha_desde, datetime.min.time())
    fecha_hasta_dt = datetime.combine(fecha_hasta + timedelta(days=1), datetime.min.time())

    # Construir filtros SQL
    params = {"from_date": fecha_desde.isoformat(), "to_date": (fecha_hasta + timedelta(days=1)).isoformat()}
    # metricas-vendedor-scope S2: a seller who sees only their own sales gets only their rows (the offsets' consumed
    # limits stay company-wide: they are the brand's agreement, not a seller's figure).
    filtros_extra = y_alcance(sm_alcance, params)

    if sucursal:
        sucursales = [s.strip() for s in sucursal.split(",") if s.strip()]
        if sucursales:
            filtros_extra += " AND sucursal = ANY(:sucursales)"
            params["sucursales"] = sucursales
    if vendedor:
        vendedores = [v.strip() for v in vendedor.split(",") if v.strip()]
        if vendedores:
            filtros_extra += " AND vendedor = ANY(:vendedores)"
            params["vendedores"] = vendedores

    if lista_productos:
        filtros_extra += " AND item_id = ANY(:productos)"
        params["productos"] = lista_productos
    if lista_marcas:
        filtros_extra += " AND marca = ANY(:marcas)"
        params["marcas"] = lista_marcas
    if lista_categorias:
        filtros_extra += " AND categoria = ANY(:categorias)"
        params["categorias"] = lista_categorias
    if lista_subcategorias:
        filtros_extra += " AND subcategoria = ANY(:subcategorias)"
        params["subcategorias"] = lista_subcategorias

    # Obtener vendedores excluidos dinámicamente
    vendedores_excluidos = get_vendedores_excluidos_str(db)

    # Ejecutar query
    query_str = get_base_ventas_query(nivel, filtros_extra, vendedores_excluidos)
    result = db.execute(text(query_str), params)
    resultados = result.fetchall()

    # Obtener offsets vigentes (solo los que aplican a fuera de ML)
    offsets = (
        db.query(OffsetGanancia)
        .filter(
            OffsetGanancia.fecha_desde <= fecha_hasta,
            or_(OffsetGanancia.fecha_hasta.is_(None), OffsetGanancia.fecha_hasta >= fecha_desde),
            OffsetGanancia.aplica_fuera == True,
            OFFSET_APLICA,
        )
        .all()
    )

    # Obtener filtros de grupo para todos los grupos con offsets
    grupo_ids = list(set(o.grupo_id for o in offsets if o.grupo_id))
    filtros_por_grupo = {}  # grupo_id -> [filtros]
    if grupo_ids:
        filtros_grupo = db.query(OffsetGrupoFiltro).filter(OffsetGrupoFiltro.grupo_id.in_(grupo_ids)).all()
        for filtro in filtros_grupo:
            if filtro.grupo_id not in filtros_por_grupo:
                filtros_por_grupo[filtro.grupo_id] = []
            filtros_por_grupo[filtro.grupo_id].append(filtro)

    # ========================================================================
    # FUNCIONES AUXILIARES PARA CONSUMO ACUMULATIVO (ML + FUERA_ML)
    # ========================================================================

    def calcular_consumo_grupo_acumulado(grupo_id, desde_dt, hasta_dt):
        """
        Calcula unidades y monto para un grupo en un rango de fechas.
        ACUMULATIVO: suma tanto ventas ML como fuera de ML.
        """
        consumo = (
            db.query(
                func.sum(OffsetGrupoConsumo.cantidad).label("total_unidades"),
                func.sum(OffsetGrupoConsumo.monto_offset_aplicado).label("total_monto_ars"),
                func.sum(OffsetGrupoConsumo.monto_offset_usd).label("total_monto_usd"),
            )
            .filter(
                OffsetGrupoConsumo.grupo_id == grupo_id,
                OffsetGrupoConsumo.fecha_venta >= desde_dt,
                OffsetGrupoConsumo.fecha_venta < hasta_dt,
                # NO filtramos por tipo_venta, así suma ML + fuera_ml
            )
            .first()
        )

        return (
            int(consumo.total_unidades or 0),
            float(consumo.total_monto_ars or 0),
            float(consumo.total_monto_usd or 0),
        )

    def calcular_consumo_individual_acumulado(offset_id, desde_dt, hasta_dt):
        """
        Calcula unidades y monto para un offset individual en un rango de fechas.
        ACUMULATIVO: suma tanto ventas ML como fuera de ML.
        """
        consumo = (
            db.query(
                func.sum(OffsetIndividualConsumo.cantidad).label("total_unidades"),
                func.sum(OffsetIndividualConsumo.monto_offset_aplicado).label("total_monto_ars"),
                func.sum(OffsetIndividualConsumo.monto_offset_usd).label("total_monto_usd"),
            )
            .filter(
                OffsetIndividualConsumo.offset_id == offset_id,
                OffsetIndividualConsumo.fecha_venta >= desde_dt,
                OffsetIndividualConsumo.fecha_venta < hasta_dt,
                # NO filtramos por tipo_venta, así suma ML + fuera_ml
            )
            .first()
        )

        return (
            int(consumo.total_unidades or 0),
            float(consumo.total_monto_ars or 0),
            float(consumo.total_monto_usd or 0),
        )

    # ========================================================================
    # PRE-CÁLCULO DE OFFSETS DE GRUPO CON LÍMITES
    # ========================================================================
    offsets_grupo_calculados = {}

    # Prefetch de resúmenes de grupo en UNA sola query (evita N+1 en el loop de abajo)
    _grupo_ids = {o.grupo_id for o in offsets if o.grupo_id}
    _resumenes_grupo = fetch_resumenes_grupo(db, _grupo_ids)

    for offset in offsets:
        if not offset.grupo_id:
            continue

        if offset.grupo_id not in offsets_grupo_calculados:
            tc = float(offset.tipo_cambio) if offset.tipo_cambio else 1.0
            offset_inicio_dt = datetime.combine(offset.fecha_desde, datetime.min.time())

            resumen = _resumenes_grupo.get(offset.grupo_id)

            if resumen:
                float(resumen.total_monto_usd or 0)
                float(resumen.total_monto_ars or 0)

                # Consumo ANTES del período filtrado
                consumo_previo_unidades = 0
                consumo_previo_offset = 0.0
                if offset_inicio_dt < fecha_desde_dt:
                    consumo_previo_unidades, consumo_previo_offset, _ = calcular_consumo_grupo_acumulado(
                        offset.grupo_id, offset_inicio_dt, fecha_desde_dt
                    )

                # Consumo del período filtrado (desde max(filtro, offset_inicio))
                periodo_inicio_dt = max(fecha_desde_dt, offset_inicio_dt)
                periodo_unidades, periodo_offset, _ = calcular_consumo_grupo_acumulado(
                    offset.grupo_id, periodo_inicio_dt, fecha_hasta_dt
                )

                limite_agotado_previo = False
                limite_aplicado = False
                max_monto_ars = (offset.max_monto_usd * tc) if offset.max_monto_usd else None

                if resumen.limite_alcanzado:
                    if offset.max_unidades is not None and consumo_previo_unidades >= offset.max_unidades:
                        limite_agotado_previo = True
                    if max_monto_ars is not None and consumo_previo_offset >= max_monto_ars:
                        limite_agotado_previo = True

                if limite_agotado_previo:
                    grupo_offset_total = 0.0
                    limite_aplicado = True
                else:
                    grupo_offset_total = periodo_offset

                    if offset.max_unidades is not None:
                        unidades_disponibles = offset.max_unidades - consumo_previo_unidades
                        if periodo_unidades >= unidades_disponibles:
                            if offset.tipo_offset == "monto_por_unidad":
                                monto_base = float(offset.monto or 0)
                                if offset.moneda == "USD" and offset.tipo_cambio:
                                    monto_base *= float(offset.tipo_cambio)
                                grupo_offset_total = monto_base * max(0, unidades_disponibles)
                            limite_aplicado = True

                    if max_monto_ars is not None:
                        monto_disponible = max_monto_ars - consumo_previo_offset
                        if grupo_offset_total >= monto_disponible:
                            grupo_offset_total = max(0, monto_disponible)
                            limite_aplicado = True

                offsets_grupo_calculados[offset.grupo_id] = {
                    "offset_total": grupo_offset_total,
                    "descripcion": offset.descripcion or f"Grupo {offset.grupo_id}",
                    "limite_aplicado": limite_aplicado,
                    "limite_agotado_previo": limite_agotado_previo,
                    "max_unidades": offset.max_unidades,
                    "max_monto_usd": offset.max_monto_usd,
                    "consumo_previo_offset": consumo_previo_offset,
                }
            else:
                offsets_grupo_calculados[offset.grupo_id] = {
                    "offset_total": 0.0,
                    "descripcion": offset.descripcion or f"Grupo {offset.grupo_id}",
                    "limite_aplicado": False,
                    "limite_agotado_previo": False,
                    "max_unidades": offset.max_unidades,
                    "max_monto_usd": offset.max_monto_usd,
                    "consumo_previo_offset": 0.0,
                    "sin_recalcular": True,
                }

    # ========================================================================
    # PRE-CÁLCULO DE OFFSETS INDIVIDUALES CON LÍMITES
    # ========================================================================
    offsets_individuales_calculados = {}

    # Prefetch de resúmenes individuales en UNA sola query (evita N+1 en el loop de abajo)
    _offset_ids_individuales = {o.id for o in offsets if o.grupo_id is None and (o.max_unidades or o.max_monto_usd)}
    _resumenes_individuales = fetch_resumenes_individuales(db, _offset_ids_individuales)

    for offset in offsets:
        if offset.grupo_id is not None:
            continue
        if not offset.max_unidades and not offset.max_monto_usd:
            continue

        tc = float(offset.tipo_cambio) if offset.tipo_cambio else 1.0
        offset_inicio_dt = datetime.combine(offset.fecha_desde, datetime.min.time())

        resumen = _resumenes_individuales.get(offset.id)

        if resumen:
            float(resumen.total_monto_usd or 0)
            float(resumen.total_monto_ars or 0)

            consumo_previo_unidades = 0
            consumo_previo_offset = 0.0
            if offset_inicio_dt < fecha_desde_dt:
                consumo_previo_unidades, consumo_previo_offset, _ = calcular_consumo_individual_acumulado(
                    offset.id, offset_inicio_dt, fecha_desde_dt
                )

            periodo_inicio_dt = max(fecha_desde_dt, offset_inicio_dt)
            periodo_unidades, periodo_offset, _ = calcular_consumo_individual_acumulado(
                offset.id, periodo_inicio_dt, fecha_hasta_dt
            )

            limite_agotado_previo = False
            limite_aplicado = False
            max_monto_ars = (float(offset.max_monto_usd) * tc) if offset.max_monto_usd else None

            if resumen.limite_alcanzado:
                if offset.max_unidades is not None and consumo_previo_unidades >= offset.max_unidades:
                    limite_agotado_previo = True
                if max_monto_ars is not None and consumo_previo_offset >= max_monto_ars:
                    limite_agotado_previo = True

            if limite_agotado_previo:
                offset_total = 0.0
                limite_aplicado = True
            else:
                offset_total = periodo_offset

                if offset.max_unidades is not None:
                    unidades_disponibles = offset.max_unidades - consumo_previo_unidades
                    if periodo_unidades >= unidades_disponibles:
                        if offset.tipo_offset == "monto_por_unidad":
                            monto_base = float(offset.monto or 0)
                            if offset.moneda == "USD" and offset.tipo_cambio:
                                monto_base *= float(offset.tipo_cambio)
                            offset_total = monto_base * max(0, unidades_disponibles)
                        limite_aplicado = True

                if max_monto_ars is not None:
                    monto_disponible = max_monto_ars - consumo_previo_offset
                    if offset_total >= monto_disponible:
                        offset_total = max(0, monto_disponible)
                        limite_aplicado = True

            offsets_individuales_calculados[offset.id] = {
                "offset_total": offset_total,
                "descripcion": offset.descripcion or f"Offset {offset.id}",
                "limite_aplicado": limite_aplicado,
                "limite_agotado_previo": limite_agotado_previo,
                "max_unidades": offset.max_unidades,
                "max_monto_usd": float(offset.max_monto_usd) if offset.max_monto_usd else None,
                "consumo_previo_offset": consumo_previo_offset,
            }
        else:
            offsets_individuales_calculados[offset.id] = {
                "offset_total": 0.0,
                "descripcion": offset.descripcion or f"Offset {offset.id}",
                "limite_aplicado": False,
                "limite_agotado_previo": False,
                "max_unidades": offset.max_unidades,
                "max_monto_usd": float(offset.max_monto_usd) if offset.max_monto_usd else None,
                "consumo_previo_offset": 0.0,
                "sin_recalcular": True,
            }

    # ========================================================================
    # FUNCIONES PARA CÁLCULO DE OFFSETS
    # ========================================================================

    def calcular_valor_offset(offset, cantidad_vendida, costo_total):
        """Calcula el valor del offset según su tipo"""
        tipo = offset.tipo_offset or "monto_fijo"
        if tipo == "monto_fijo":
            return float(offset.monto or 0)
        elif tipo == "monto_por_unidad":
            monto_base = float(offset.monto or 0)
            if offset.moneda == "USD" and offset.tipo_cambio:
                monto_base *= float(offset.tipo_cambio)
            return monto_base * cantidad_vendida
        elif tipo == "porcentaje_costo":
            return (float(offset.porcentaje or 0) / 100) * costo_total
        return float(offset.monto or 0)

    # A seller who sees only their own sales gets a card's offset on their own units and cost too, never on the other
    # sellers' volume of the same brand/category/product (S2).
    alcance_offset_params: dict = {}
    alcance_offset = y_alcance(sm_alcance, alcance_offset_params)

    def obtener_ventas_periodo_offset_fuera(offset, filtro_sql_extra="", filtro_params=None):
        """
        Obtiene cantidad y costo de ventas FUERA de ML para un offset,
        considerando su fecha_desde. Usa tabla de métricas pre-calculada.

        Args:
            offset: Objeto OffsetGanancia
            filtro_sql_extra: SQL WHERE clause adicional con placeholders
            filtro_params: Dict con valores para los placeholders
        """
        offset_inicio_dt = datetime.combine(offset.fecha_desde, datetime.min.time())
        periodo_inicio = max(fecha_desde_dt, offset_inicio_dt)

        if periodo_inicio >= fecha_hasta_dt:
            return 0, 0.0

        query_ventas = f"""
        SELECT
            SUM(cantidad * signo) as cantidad,
            SUM(costo_total * signo) FILTER (WHERE costo_total <> 0) as costo
        FROM ventas_fuera_ml_metricas
        WHERE fecha_venta >= :periodo_inicio AND fecha_venta < :periodo_fin
            AND agregado_no_cuadra_at IS NULL
            {filtro_sql_extra}{alcance_offset}
            AND {metrica_presente("ventas_fuera_ml_metricas")}
        """

        params = {"periodo_inicio": periodo_inicio.date().isoformat(), "periodo_fin": fecha_hasta_dt.date().isoformat()}
        if filtro_params:
            params.update(filtro_params)
        params.update(alcance_offset_params)

        result = db.execute(text(query_ventas), params).first()

        return int(result.cantidad or 0), float(result.costo or 0)

    def get_offset_nivel_nombre(offset):
        """Obtiene el nivel y nombre del offset para el desglose"""
        if offset.item_id:
            return "producto", f"Producto {offset.item_id}"
        elif offset.subcategoria_id:
            return "subcategoria", f"Subcat {offset.subcategoria_id}"
        elif offset.categoria:
            return "categoria", offset.categoria
        elif offset.marca:
            return "marca", offset.marca
        return "otro", "Offset"

    def es_de_empresa(offset) -> bool:
        """A fixed, limited or group offset: an agreement on the whole company's volume (its consumption has no
        seller). A seller who sees only their own sales does not get it on their cards, fail closed (S2); per-unit and
        %-of-cost offsets without a limit count their own units and cost (`alcance_offset`)."""
        return (
            offset.grupo_id in offsets_grupo_calculados
            or offset.id in offsets_individuales_calculados
            or (offset.tipo_offset or "monto_fijo") == "monto_fijo"
        )

    def calcular_offsets_para_card(card_nombre, card_identificador, cantidad_vendida, costo_total):
        """Calcula todos los offsets aplicables a una card"""
        offset_total = 0.0
        desglose = []
        grupos_procesados = set()

        for offset in offsets:
            if sm_alcance is not None and es_de_empresa(offset):
                continue
            valor_offset = 0.0
            aplica = False
            nivel_offset, nombre_nivel = get_offset_nivel_nombre(offset)

            # Offsets de grupo con límites pre-calculados
            if offset.grupo_id and offset.grupo_id in offsets_grupo_calculados:
                if offset.grupo_id in grupos_procesados:
                    continue

                aplica_a_card = False
                if nivel == "marca" and offset.marca == card_nombre:
                    aplica_a_card = True
                elif nivel == "categoria" and offset.categoria == card_nombre:
                    aplica_a_card = True
                elif nivel == "producto" and offset.item_id and str(offset.item_id) == str(card_identificador):
                    aplica_a_card = True

                if aplica_a_card:
                    grupos_procesados.add(offset.grupo_id)
                    grupo_info = offsets_grupo_calculados[offset.grupo_id]

                    limite_texto = ""
                    if grupo_info["limite_aplicado"]:
                        if grupo_info.get("max_monto_usd"):
                            limite_texto = f" (máx USD {grupo_info['max_monto_usd']:,.0f})"
                        elif grupo_info.get("max_unidades"):
                            limite_texto = f" (máx {grupo_info['max_unidades']} un.)"

                    desglose.append(
                        DesgloseOffset(
                            descripcion=f"{grupo_info['descripcion']}{limite_texto}",
                            nivel="grupo",
                            nombre_nivel=f"Grupo {offset.grupo_id}",
                            tipo_offset=offset.tipo_offset or "monto_fijo",
                            monto=grupo_info["offset_total"],
                        )
                    )
                    offset_total += grupo_info["offset_total"]
                continue

            # Offsets individuales con límites pre-calculados
            if offset.id in offsets_individuales_calculados:
                offset_info = offsets_individuales_calculados[offset.id]

                aplica_a_card = False
                if nivel == "marca" and offset.marca == card_nombre:
                    aplica_a_card = True
                elif nivel == "categoria" and offset.categoria == card_nombre:
                    aplica_a_card = True
                elif nivel == "producto" and offset.item_id and str(offset.item_id) == str(card_identificador):
                    aplica_a_card = True

                if aplica_a_card:
                    limite_texto = ""
                    if offset_info["limite_aplicado"]:
                        if offset_info.get("max_monto_usd"):
                            limite_texto = f" (máx USD {offset_info['max_monto_usd']:,.0f})"
                        elif offset_info.get("max_unidades"):
                            limite_texto = f" (máx {offset_info['max_unidades']} un.)"

                    desglose.append(
                        DesgloseOffset(
                            descripcion=f"{offset_info['descripcion']}{limite_texto}",
                            nivel=nivel_offset,
                            nombre_nivel=nombre_nivel,
                            tipo_offset=offset.tipo_offset or "monto_fijo",
                            monto=offset_info["offset_total"],
                        )
                    )
                    offset_total += offset_info["offset_total"]
                continue

            # Offsets sin grupo y sin límites - usar fecha de inicio del offset
            if (
                nivel == "marca"
                and offset.marca == card_nombre
                and not offset.categoria
                and not offset.subcategoria_id
                and not offset.item_id
            ):
                cant, costo = obtener_ventas_periodo_offset_fuera(
                    offset, " AND marca = :filter_marca", {"filter_marca": card_nombre}
                )
                if cant > 0:
                    valor_offset = calcular_valor_offset(offset, cant, costo)
                    aplica = True
            elif (
                nivel == "categoria"
                and offset.categoria == card_nombre
                and not offset.subcategoria_id
                and not offset.item_id
            ):
                cant, costo = obtener_ventas_periodo_offset_fuera(
                    offset, " AND categoria = :filter_categoria", {"filter_categoria": card_nombre}
                )
                if cant > 0:
                    valor_offset = calcular_valor_offset(offset, cant, costo)
                    aplica = True
            elif nivel == "producto" and offset.item_id and str(offset.item_id) == str(card_identificador):
                cant, costo = obtener_ventas_periodo_offset_fuera(
                    offset, " AND item_id = :filter_item_id", {"filter_item_id": offset.item_id}
                )
                if cant > 0:
                    valor_offset = calcular_valor_offset(offset, cant, costo)
                    aplica = True

            if aplica and valor_offset != 0:
                offset_total += valor_offset
                desglose.append(
                    DesgloseOffset(
                        descripcion=offset.descripcion or f"Offset {offset.id}",
                        nivel=nivel_offset,
                        nombre_nivel=nombre_nivel,
                        tipo_offset=offset.tipo_offset or "monto_fijo",
                        monto=valor_offset,
                    )
                )

        return offset_total, desglose if desglose else None

    # ========================================================================
    # CONSTRUIR CARDS
    # ========================================================================
    cards = []
    total_ventas = 0
    total_monto_venta = 0.0
    total_costo = 0.0
    total_ganancia = 0.0
    total_offset = 0.0
    total_sin_costo = 0
    total_con_costo = False
    total_desglose_offsets = []

    for r in resultados:
        cantidad_vendida = r.total_ventas
        tiene_costo = r.lineas_con_costo > 0
        # Only the sales with a known cost: an unknown one adds nothing to the cost (porcentaje_costo offsets too).
        costo_con_costo = float(r.costo_con_costo) if tiene_costo else 0.0

        # Calcular offsets con desglose
        offset_aplicable, desglose_offsets = calcular_offsets_para_card(
            r.nombre, r.identificador, cantidad_vendida, costo_con_costo
        )

        monto_venta = float(r.monto_venta or 0)
        ganancia_con_costo = markup_promedio = ganancia_con_offset = markup_con_offset = None
        if tiene_costo:
            ganancia_con_costo = float(r.monto_con_costo) - costo_con_costo
            markup_promedio = ((ganancia_con_costo / costo_con_costo) * 100) if costo_con_costo > 0 else 0
            ganancia_con_offset = ganancia_con_costo + offset_aplicable
            markup_con_offset = ((ganancia_con_offset / costo_con_costo) * 100) if costo_con_costo > 0 else 0

        cards.append(
            CardRentabilidadFuera(
                nombre=r.nombre or "Sin nombre",
                tipo=nivel,
                identificador=str(r.identificador) if r.identificador else None,
                total_ventas=r.total_ventas,
                monto_venta=monto_venta,
                costo_total=costo_con_costo if tiene_costo else None,
                ganancia=ganancia_con_costo,
                markup_promedio=markup_promedio,
                ventas_sin_costo=r.ventas_sin_costo,
                offset_total=offset_aplicable,
                ganancia_con_offset=ganancia_con_offset,
                markup_con_offset=markup_con_offset,
                desglose_offsets=desglose_offsets,
            )
        )

        total_ventas += r.total_ventas
        total_monto_venta += monto_venta
        total_sin_costo += r.ventas_sin_costo
        if tiene_costo:
            total_con_costo = True
            total_costo += costo_con_costo
            total_ganancia += ganancia_con_costo
        total_offset += offset_aplicable
        if desglose_offsets:
            total_desglose_offsets.extend(desglose_offsets)

    cards.sort(key=lambda c: c.monto_venta, reverse=True)

    # Agrupar desglose de offsets totales
    desglose_totales_agrupado = {}
    for d in total_desglose_offsets:
        key = (d.descripcion, d.nivel, d.nombre_nivel, d.tipo_offset)
        if key not in desglose_totales_agrupado:
            desglose_totales_agrupado[key] = DesgloseOffset(
                descripcion=d.descripcion,
                nivel=d.nivel,
                nombre_nivel=d.nombre_nivel,
                tipo_offset=d.tipo_offset,
                monto=0,
            )
        desglose_totales_agrupado[key].monto += d.monto

    total_markup = total_ganancia_con_offset = total_markup_con_offset = None
    if total_con_costo:
        total_markup = ((total_ganancia / total_costo) * 100) if total_costo > 0 else 0
        total_ganancia_con_offset = total_ganancia + total_offset
        total_markup_con_offset = ((total_ganancia_con_offset / total_costo) * 100) if total_costo > 0 else 0

    totales = CardRentabilidadFuera(
        nombre="TOTAL",
        tipo="total",
        identificador=None,
        total_ventas=total_ventas,
        monto_venta=total_monto_venta,
        costo_total=total_costo if total_con_costo else None,
        ganancia=total_ganancia if total_con_costo else None,
        markup_promedio=total_markup,
        ventas_sin_costo=total_sin_costo,
        offset_total=total_offset,
        ganancia_con_offset=total_ganancia_con_offset,
        markup_con_offset=total_markup_con_offset,
        desglose_offsets=list(desglose_totales_agrupado.values()) if desglose_totales_agrupado else None,
    )

    # Cost, ganancia $ (with its offsets) and markup % each by its own permission (metricas-vendedor-scope S3)
    return visibles(
        RentabilidadFueraResponse(
            cards=cards,
            totales=totales,
            filtros_aplicados={
                "fecha_desde": fecha_desde.isoformat(),
                "fecha_hasta": fecha_hasta.isoformat(),
                "marcas": lista_marcas,
                "categorias": lista_categorias,
                "subcategorias": lista_subcategorias,
                "productos": lista_productos,
                "nivel_agrupacion": nivel,
            },
        ),
        ocultas,
    )


@router.get("/rentabilidad-fuera/buscar-productos", response_model=List[ProductoBusquedaFuera])
def buscar_productos_fuera(
    q: str = Query(..., min_length=2, description="Término de búsqueda"),
    fecha_desde: date = Query(...),
    fecha_hasta: date = Query(...),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursal"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedor"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    sm_alcance: Optional[int] = Depends(alcance_sm),
):
    """
    Busca productos por código o descripción que tengan ventas en el período.
    Usa tabla de métricas pre-calculada.
    """
    search_term = f"%{q}%"

    filtros_extra = ""
    params = {
        "from_date": fecha_desde.isoformat(),
        "to_date": (fecha_hasta + timedelta(days=1)).isoformat(),
        "search": search_term,
    }
    filtros_extra += y_alcance(sm_alcance, params)  # a scoped seller's own products only (metricas-vendedor-scope S2)

    if sucursal:
        sucursales = [s.strip() for s in sucursal.split(",") if s.strip()]
        if sucursales:
            filtros_extra += " AND sucursal = ANY(:sucursales)"
            params["sucursales"] = sucursales
    if vendedor:
        vendedores = [v.strip() for v in vendedor.split(",") if v.strip()]
        if vendedores:
            filtros_extra += " AND vendedor = ANY(:vendedores)"
            params["vendedores"] = vendedores

    query = f"""
    SELECT DISTINCT
        item_id,
        TRIM(codigo) AS codigo,
        descripcion,
        marca,
        categoria
    FROM ventas_fuera_ml_metricas
    WHERE fecha_venta BETWEEN :from_date AND :to_date
        AND agregado_no_cuadra_at IS NULL
        AND (codigo ILIKE :search OR descripcion ILIKE :search)
        {filtros_extra}
        AND {metrica_presente("ventas_fuera_ml_metricas")}
    LIMIT 50
    """

    result = db.execute(text(query), params)

    return [
        ProductoBusquedaFuera(
            item_id=r.item_id,
            codigo=r.codigo or "",
            descripcion=r.descripcion or "",
            marca=r.marca,
            categoria=r.categoria,
        )
        for r in result
        if r.item_id
    ]


@router.get("/rentabilidad-fuera/filtros")
def obtener_filtros_disponibles_fuera(
    fecha_desde: date = Query(...),
    fecha_hasta: date = Query(...),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursal"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedor"),
    marcas: Optional[str] = Query(None),
    categorias: Optional[str] = Query(None),
    subcategorias: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    sm_alcance: Optional[int] = Depends(alcance_sm),
):
    """
    Obtiene los valores disponibles para los filtros basado en los datos del período.
    Usa tabla de métricas pre-calculada.
    """
    lista_marcas = [m.strip() for m in marcas.split(",")] if marcas else []
    lista_categorias = [c.strip() for c in categorias.split(",")] if categorias else []
    lista_subcategorias = [s.strip() for s in subcategorias.split(",")] if subcategorias else []

    params = {"from_date": fecha_desde.isoformat(), "to_date": (fecha_hasta + timedelta(days=1)).isoformat()}

    base_where = "WHERE fecha_venta BETWEEN :from_date AND :to_date AND agregado_no_cuadra_at IS NULL"
    filtros_extra = ""
    # A document gone from GBP (study §7.2) offers no filter value
    base_where += " AND " + metrica_presente("ventas_fuera_ml_metricas")
    base_where += y_alcance(sm_alcance, params)  # a scoped seller's own values only (metricas-vendedor-scope S2)

    if sucursal:
        sucursales = [s.strip() for s in sucursal.split(",") if s.strip()]
        if sucursales:
            filtros_extra += " AND sucursal = ANY(:sucursales)"
            params["sucursales"] = sucursales
    if vendedor:
        vendedores = [v.strip() for v in vendedor.split(",") if v.strip()]
        if vendedores:
            filtros_extra += " AND vendedor = ANY(:vendedores)"
            params["vendedores"] = vendedores

    # Marcas
    marcas_where = base_where
    if lista_categorias:
        marcas_where += " AND categoria = ANY(:cat_m)"
        params["cat_m"] = lista_categorias
    if lista_subcategorias:
        marcas_where += " AND subcategoria = ANY(:subcat_m)"
        params["subcat_m"] = lista_subcategorias

    marcas_query = f"""
    SELECT DISTINCT marca
    FROM ventas_fuera_ml_metricas
    {marcas_where}
        AND marca IS NOT NULL
    ORDER BY marca
    """
    marcas_result = db.execute(text(marcas_query), params).fetchall()

    # Categorías
    cats_where = base_where
    if lista_marcas:
        cats_where += " AND marca = ANY(:marca_c)"
        params["marca_c"] = lista_marcas
    if lista_subcategorias:
        cats_where += " AND subcategoria = ANY(:subcat_c)"
        params["subcat_c"] = lista_subcategorias

    cats_query = f"""
    SELECT DISTINCT categoria
    FROM ventas_fuera_ml_metricas
    {cats_where}
        AND categoria IS NOT NULL
    ORDER BY categoria
    """
    cats_result = db.execute(text(cats_query), params).fetchall()

    # Subcategorías
    subcats_where = base_where
    if lista_marcas:
        subcats_where += " AND marca = ANY(:marca_s)"
        params["marca_s"] = lista_marcas
    if lista_categorias:
        subcats_where += " AND categoria = ANY(:cat_s)"
        params["cat_s"] = lista_categorias

    subcats_query = f"""
    SELECT DISTINCT subcategoria
    FROM ventas_fuera_ml_metricas
    {subcats_where}
        AND subcategoria IS NOT NULL
    ORDER BY subcategoria
    """
    subcats_result = db.execute(text(subcats_query), params).fetchall()

    return {
        # Brands without stock and without an admin exception are not offered; a selected one stays.
        "marcas": filter_visible_brands(db, [m[0] for m in marcas_result if m[0]], keep=lista_marcas),
        "categorias": [c[0] for c in cats_result if c[0]],
        "subcategorias": [s[0] for s in subcats_result if s[0]],
    }
