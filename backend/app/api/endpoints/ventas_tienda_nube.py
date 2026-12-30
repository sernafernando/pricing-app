"""
Endpoints para métricas de ventas de Tienda Nube
Filtra específicamente por facturas de Tienda Nube (df_id 113, 114)
Incluye comisión configurable desde pricing_constants
"""

import functools
from fastapi import APIRouter, Depends, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import text, and_, or_
from typing import Any, Callable, List, Optional
from datetime import datetime, date
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from app.core.database import get_db
from app.api.deps import get_current_user, require_permiso
from app.core.exceptions import ErrorCode, api_error
from app.services import costo_d
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.permisos_service import PermisosService
from app.services import ventas_costo_manual as costo_manual
from app.services import ventas_gbp_costo_si as costo_si_gbp
from app.services.ventas_fuera_gbp.listado import filas_listado
from app.models.pricing_constants import PricingConstants
from app.services.ventas_fuera_gbp.borrado_en_gbp import documento_presente, metrica_presente

# Tienda Nube's dashboard (`/dashboard-tienda-nube`, its only consumer): its screen's permission. Its cost, ganancia
# and markups only with `ventas_tn.ver_ganancia`, blank otherwise (`_sin_costo`): MARKETING opens the dashboard
# without it (metricas-vendedor-scope, 09/12).
VER_DASHBOARD_TN = "ventas_tn.ver_dashboard"
VER_GANANCIA_TN = "ventas_tn.ver_ganancia"
# Its writes (a sale's brand, category, customer... as an override or on the metric, its payment method): their own
# permission; a manual cost alone keeps asking `ventas.editar_costo` only (`costo_manual`).
EDITAR_OVERRIDES_TN = "ventas_tn.editar_overrides"
_CAMPOS_SIN_COSTO = (
    "codigo",
    "descripcion",
    "marca",
    "categoria",
    "subcategoria",
    "cliente",
    "cantidad",
    "precio_unitario",
)
COSTO_TN = frozenset(
    {
        "costo_unitario",
        "costo_pesos_sin_iva",
        "costo_total",
        "ganancia",
        "ganancia_total",
        "markup",
        "markup_porcentaje",
        "markup_promedio",
    }
)
router = APIRouter(dependencies=[Depends(require_permiso(VER_DASHBOARD_TN))])


def _exigir_editar_overrides(db: Session, usuario: Any, cambio: Any) -> None:
    """403 (INSUFFICIENT_PERMISSIONS, like `require_permiso`) without `ventas_tn.editar_overrides`, unless `cambio` (a
    request or a stored override) is a manual cost alone, which only `ventas.editar_costo` guards."""
    solo_costo = getattr(cambio, "costo_unitario", None) is not None and all(
        getattr(cambio, campo, None) is None for campo in _CAMPOS_SIN_COSTO
    )
    if not solo_costo and not PermisosService(db).tiene_permiso(usuario, EDITAR_OVERRIDES_TN):
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Permiso requerido: {EDITAR_OVERRIDES_TN}")


def _sin_costo(modelo: Any = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """The endpoint's answer with every `COSTO_TN` figure blanked (`visibilidad.ocultar`) for a caller without
    `ventas_tn.ver_ganancia`. The blanked answer skips FastAPI's response model, so it goes through `modelo` (the
    route's `response_model`) first: no field the model drops ever leaks. The endpoint takes `db` and `current_user`
    by keyword, as FastAPI calls it."""
    adaptador = TypeAdapter(modelo) if modelo is not None else None

    def decorar(endpoint: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(endpoint)
        def con_permiso(*args: Any, **kwargs: Any) -> Any:
            respuesta = endpoint(*args, **kwargs)
            if PermisosService(kwargs["db"]).tiene_permiso(kwargs["current_user"], VER_GANANCIA_TN):
                return respuesta
            if adaptador is not None:
                respuesta = adaptador.dump_python(
                    adaptador.validate_python(respuesta, from_attributes=True), mode="json"
                )
            return JSONResponse(vis.ocultar(jsonable_encoder(respuesta), COSTO_TN))

        return con_permiso

    return decorar


def get_comision_tienda_nube(db: Session, fecha: date = None) -> float:
    """Obtiene la comisión de Tienda Nube vigente para una fecha"""
    if fecha is None:
        fecha = date.today()

    constants = (
        db.query(PricingConstants)
        .filter(
            and_(
                PricingConstants.fecha_desde <= fecha,
                or_(PricingConstants.fecha_hasta.is_(None), PricingConstants.fecha_hasta >= fecha),
            )
        )
        .order_by(PricingConstants.fecha_desde.desc())
        .first()
    )

    if constants and constants.comision_tienda_nube is not None:
        return float(constants.comision_tienda_nube)
    return 1.0  # Default 1% (debe venir de constantes)


# ============================================================================
# Constantes para Tienda Nube
# ============================================================================

# df_id de facturas de Tienda Nube
DF_TIENDA_NUBE = [113, 114]

# sd_id para ventas y devoluciones
SD_VENTAS = [1, 4, 21, 56]
SD_DEVOLUCIONES = [3, 6, 23, 66]
SD_TODOS = SD_VENTAS + SD_DEVOLUCIONES

# Items excluidos
ITEMS_EXCLUIDOS = [16, 460]

# Clientes excluidos
CLIENTES_EXCLUIDOS = [11, 3900]

# Strings pre-generados para queries
DF_IDS_STR = ",".join(map(str, DF_TIENDA_NUBE))
SD_IDS_STR = ",".join(map(str, SD_TODOS))
ITEMS_EXCLUIDOS_STR = ",".join(map(str, ITEMS_EXCLUIDOS))
CLIENTES_EXCLUIDOS_STR = ",".join(map(str, CLIENTES_EXCLUIDOS))


# ============================================================================
# Schemas
# ============================================================================


class VentaTiendaNubeResponse(BaseModel):
    """Respuesta detallada de una venta de Tienda Nube"""

    id_operacion: int
    metrica_id: Optional[int] = None
    sucursal: Optional[str]
    cliente: Optional[str]
    clase_fiscal: Optional[str]
    tipo_documento: Optional[str]
    documento_numero: Optional[str]
    domicilio: Optional[str]
    ciudad: Optional[str]
    provincia: Optional[str]
    fecha: Optional[datetime]
    tipo_comprobante: Optional[str]
    clase: Optional[str]
    punto_de_venta: Optional[int]
    numero_comprobante: Optional[str]
    marca: Optional[str]
    categoria: Optional[str]
    subcategoria: Optional[str]
    codigo_item: Optional[str]
    descripcion: Optional[str]
    cantidad: Optional[Decimal]
    precio_unitario_sin_iva: Optional[Decimal]
    iva_porcentaje: Optional[Decimal]
    cambio_al_momento: Optional[Decimal]
    precio_final_sin_iva: Optional[Decimal]
    monto_iva: Optional[Decimal]
    precio_final_con_iva: Optional[Decimal]
    costo_pesos_sin_iva: Optional[Decimal]
    comision_tn_porcentaje: Optional[Decimal]  # Comisión de Tienda Nube en %
    comision_tn_pesos: Optional[Decimal]  # Comisión de Tienda Nube en $
    monto_limpio: Optional[Decimal]  # Monto venta - comisión
    ganancia: Optional[Decimal]  # Monto limpio - costo
    markup: Optional[Decimal]
    vendedor: Optional[str]

    model_config = ConfigDict(from_attributes=True)


class VentaTiendaNubeStatsResponse(BaseModel):
    """Estadísticas agregadas de ventas de Tienda Nube"""

    total_ventas: int
    total_unidades: Decimal
    monto_total_sin_iva: Decimal
    monto_total_con_iva: Decimal
    comision_tn_total: Decimal  # Comisión total de Tienda Nube
    monto_limpio_total: Decimal  # Monto - comisión
    costo_total: Decimal
    ganancia_total: Decimal  # Monto limpio - costo
    markup_promedio: Optional[Decimal]
    por_sucursal: dict
    por_vendedor: dict
    sucursales_disponibles: List[str]
    vendedores_disponibles: List[str]


class VentaTiendaNubePorMarcaResponse(BaseModel):
    """Ventas agrupadas por marca"""

    marca: Optional[str]
    total_ventas: int
    unidades_vendidas: Decimal
    monto_sin_iva: Decimal
    costo_total: Decimal
    markup_promedio: Optional[Decimal]


class OperacionTiendaNubeResponse(BaseModel):
    """Respuesta de operación desde métricas (para detalle de operaciones con paginación)"""

    metrica_id: int
    id_operacion: int
    sucursal: Optional[str]
    cliente: Optional[str]
    vendedor: Optional[str]
    fecha: Optional[datetime]
    tipo_comprobante: Optional[str]
    numero_comprobante: Optional[str]
    marca: Optional[str]
    categoria: Optional[str]
    subcategoria: Optional[str]
    codigo_item: Optional[str]
    descripcion: Optional[str]
    cantidad: float
    precio_unitario_sin_iva: float
    iva_porcentaje: float
    precio_final_sin_iva: float
    monto_iva: float
    precio_final_con_iva: float
    costo_unitario: Optional[float]  # None = unknown cost (no costo SI / USD rate): shown as sin costo
    costo_pesos_sin_iva: Optional[float]
    comision_tn_porcentaje: float
    comision_tn_pesos: float
    markup: Optional[float]
    ganancia: Optional[float]  # None when the cost is unknown
    signo: int


class CountResponse(BaseModel):
    """Response para endpoints de conteo (usado en paginación)"""

    total: int


# ============================================================================
# Helpers
# ============================================================================


# The GBP line's product, as every query of this module resolves it (costo SI reader, sell-in-costo-si T3 PR 9).
_GBP_ITEM = costo_si_gbp.GBP_ITEM.format(t="tit")


def get_ventas_tienda_nube_query():
    """
    Query principal para obtener ventas de Tienda Nube.
    Similar a ventas_fuera_ml pero filtrando solo por df_id de TN.
    """
    return f"""
    WITH CostoCalculado AS (
        SELECT
            tit.it_transaction,
            tit.item_id,
            tit.it_qty,
            CASE
                WHEN tct.sd_id IN (1, 4, 21, 56) THEN 1
                WHEN tct.sd_id IN (3, 6, 23, 66) THEN -1
                ELSE 0
            END as plusorminus,
            tct.ct_date,
            tct.bra_id,
            -- Costo SI en pesos de la fecha de venta (costo_si.lote), con Costo D (el % vigente a la fecha, app/services/costo_d.py) encima
            {costo_si_gbp.costo_unitario_ars("cs", _GBP_ITEM, "tit.comp_id", "tit.ct_transaction")}
            * {costo_d.factor_sql_texto("tct.ct_date")} AS costo_unitario
        FROM tb_item_transactions tit
        LEFT JOIN tb_commercial_transactions tct ON tct.ct_transaction = tit.ct_transaction
        {costo_si_gbp.join("cs", _GBP_ITEM, "tct.ct_date::date")}
        WHERE tct.ct_date BETWEEN :from_date AND :to_date
          AND tct.sd_id IN ({SD_IDS_STR})
          AND tct.df_id IN ({DF_IDS_STR})
    )
    SELECT
        tit.it_transaction as id_operacion,
        tb.bra_desc as sucursal,
        tc.cust_name as cliente,
        tfc.fc_desc as clase_fiscal,
        ttnt.tnt_desc as tipo_documento,
        tc.cust_taxnumber as documento_numero,
        tc.cust_address as domicilio,
        tc.cust_city as ciudad,
        ts.state_desc as provincia,
        tct.ct_date as fecha,
        tdf.df_desc as tipo_comprobante,
        tct.ct_kindof as clase,
        tct.ct_pointofsale as punto_de_venta,
        tct.ct_docnumber as numero_comprobante,
        tbd.brand_desc as marca,
        tcc.cat_desc as categoria,
        tsc.subcat_desc as subcategoria,
        ti.item_code as codigo_item,
        COALESCE(ti.item_desc, titd.itm_desc) as descripcion,

        tct.ct_acurrencyexchange as cambio_al_momento,
        tsm.sm_name as vendedor,
        COALESCE(ttn.tax_percentage, 21.0) as iva_porcentaje,
        CASE
            WHEN tct.sd_id IN (1, 4, 21, 56) THEN 1
            WHEN tct.sd_id IN (3, 6, 23, 66) THEN -1
            ELSE 1
        END as signo,

        -- The line as the shared rule reads it (`ventas_fuera_gbp.lineas`): its own amounts and cost; the rows
        -- (a combo folded into its own line) are built by `ventas_fuera_gbp.listado`
        tit.it_transaction,
        tit.ct_transaction,
        tit.it_order,
        {_GBP_ITEM} as item_id,
        tit.it_qty as cantidad,
        tit.it_price,
        tit.it_price as monto_unitario,
        tit.it_price * tit.it_qty as monto_total,
        COALESCE(tit.it_isassociationgroup, false) as en_grupo,
        tit.it_priceofcost,
        EXISTS (SELECT 1 FROM combo_componentes ccx WHERE ccx.combo_item_id = {_GBP_ITEM}) as es_item_combo,
        cc.costo_unitario,
        cc.costo_unitario * tit.it_qty as costo_total,
        tsc.subcat_id

    FROM tb_item_transactions tit

    LEFT JOIN tb_commercial_transactions tct
        ON tct.comp_id = tit.comp_id
        AND tct.ct_transaction = tit.ct_transaction

    LEFT JOIN tb_item ti
        ON ti.comp_id = tit.comp_id
        AND ti.item_id = COALESCE(tit.item_id, tit.it_item_id_origin, tit.item_idfrompreinvoice)

    LEFT JOIN tb_customer tc
        ON tc.comp_id = tct.comp_id
        AND tc.cust_id = COALESCE(tct.cust_id, tct.ws_cust_id)

    LEFT JOIN tb_fiscal_class tfc
        ON tfc.fc_id = tc.fc_id

    LEFT JOIN tb_state ts
        ON ts.country_id = tc.country_id
        AND ts.state_id = tc.state_id

    LEFT JOIN tb_tax_number_type ttnt
        ON ttnt.tnt_id = tc.tnt_id

    LEFT JOIN tb_category tcc
        ON tcc.comp_id = ti.comp_id
        AND tcc.cat_id = ti.cat_id

    LEFT JOIN tb_subcategory tsc
        ON tsc.comp_id = ti.comp_id
        AND tsc.cat_id = ti.cat_id
        AND tsc.subcat_id = ti.subcat_id

    LEFT JOIN tb_brand tbd
        ON tbd.comp_id = ti.comp_id
        AND tbd.brand_id = ti.brand_id

    LEFT JOIN tb_document_file tdf
        ON tdf.comp_id = tct.comp_id
        AND tdf.bra_id = tct.bra_id
        AND tdf.df_id = tct.df_id

    LEFT JOIN tb_item_taxes titx
        ON titx.comp_id = tit.comp_id
        AND titx.item_id = COALESCE(tit.item_id, tit.it_item_id_origin, tit.item_idfrompreinvoice)

    LEFT JOIN tb_tax_name ttn
        ON ttn.comp_id = tit.comp_id
        AND ttn.tax_id = titx.tax_id

    LEFT JOIN tb_salesman tsm
        ON tsm.sm_id = tct.sm_id

    LEFT JOIN tb_branch tb
        ON tb.comp_id = tit.comp_id
        AND tb.bra_id = tct.bra_id

    LEFT JOIN tb_item_transaction_details titd
        ON titd.comp_id = tit.comp_id
        AND titd.bra_id = tit.bra_id
        AND titd.it_transaction = tit.it_transaction

    LEFT JOIN CostoCalculado cc
        ON cc.it_transaction = tit.it_transaction

    WHERE tct.ct_date BETWEEN :from_date AND :to_date
        AND tct.df_id IN ({DF_IDS_STR})
        AND {documento_presente("tct")}
        AND (tit.item_id NOT IN ({ITEMS_EXCLUIDOS_STR}) OR tit.item_id IS NULL)
        AND COALESCE(tct.cust_id, tct.ws_cust_id) NOT IN ({CLIENTES_EXCLUIDOS_STR})
        AND tct.sd_id IN ({SD_IDS_STR})
        AND tit.it_qty <> 0
        AND NOT (
            CASE
                WHEN tit.item_id IS NULL AND tit.it_item_id_origin IS NULL
                THEN COALESCE(titd.itm_desc, '')
                ELSE COALESCE(ti.item_desc, '')
            END ILIKE '%envio%'
        )

    ORDER BY tct.ct_date DESC, tct.ct_transaction, tit.it_transaction
    """


# ============================================================================
# Endpoints
# ============================================================================


@router.get("/ventas-tienda-nube", response_model=List[VentaTiendaNubeResponse])
@_sin_costo(List[VentaTiendaNubeResponse])
def get_ventas_tienda_nube(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursal"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedor"),
    marca: Optional[str] = Query(None, description="Filtrar por marca"),
    cliente: Optional[str] = Query(None, description="Filtrar por cliente"),
    limit: int = Query(1000, le=10000, description="Límite de resultados"),
    offset: int = Query(0, description="Offset para paginación"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas de Tienda Nube con métricas calculadas.
    Filtra específicamente por facturas de Tienda Nube (df_id 113, 114).
    Incluye comisión de TN configurable desde admin.
    """
    # Obtener comisión de TN vigente
    fecha_desde = datetime.strptime(from_date, "%Y-%m-%d").date()
    comision_tn_pct = get_comision_tienda_nube(db, fecha_desde)

    # One row per GBP line; the shared rule folds a combo into one row and pages by rows (`ventas_fuera_gbp.listado`)
    result = db.execute(
        # streamed: filas_listado stops reading once the page is full
        text(get_ventas_tienda_nube_query()).execution_options(stream_results=True, yield_per=500),
        {"from_date": from_date, "to_date": to_date + " 23:59:59"},
    )
    rows = filas_listado(result.mappings(), limit, offset)
    result.close()  # the page may end before the streamed rows do

    # Parsear filtros múltiples
    sucursales_list = [s.strip() for s in sucursal.split(",") if s.strip()] if sucursal else []
    vendedores_list = [v.strip() for v in vendedor.split(",") if v.strip()] if vendedor else []

    ventas = []
    for row_dict in rows:
        # Aplicar filtros opcionales (con lógica OR para múltiples valores)
        if sucursales_list and row_dict.get("sucursal") not in sucursales_list:
            continue
        if vendedores_list and row_dict.get("vendedor") not in vendedores_list:
            continue
        if marca and row_dict.get("marca") != marca:
            continue
        if cliente and cliente.lower() not in (row_dict.get("cliente") or "").lower():
            continue

        # Calcular comisión de TN y ganancia
        precio_final = float(row_dict.get("precio_final_sin_iva") or 0)
        costo = row_dict.get("costo_pesos_sin_iva")  # None = unknown cost (interface §7): no ganancia either

        comision_tn_pesos = precio_final * (comision_tn_pct / 100)
        monto_limpio = precio_final - comision_tn_pesos
        ganancia = None if costo is None else monto_limpio - float(costo)

        row_dict["comision_tn_porcentaje"] = comision_tn_pct
        row_dict["comision_tn_pesos"] = comision_tn_pesos
        row_dict["monto_limpio"] = monto_limpio
        row_dict["ganancia"] = ganancia

        ventas.append(row_dict)

    return ventas


@router.get("/ventas-tienda-nube/stats")
@_sin_costo()
def get_ventas_tienda_nube_stats(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursales (separadas por coma)"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedores (separados por coma)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene estadísticas agregadas de ventas de Tienda Nube.
    Usa la tabla de métricas pre-calculadas para mayor performance.
    """
    # Construir cláusula WHERE dinámica
    where_clause = "WHERE fecha_venta BETWEEN :from_date AND :to_date"
    params = {"from_date": from_date, "to_date": to_date + " 23:59:59"}

    if sucursal:
        sucursales = [s.strip() for s in sucursal.split(",") if s.strip()]
        if sucursales:
            # Crear placeholders dinámicos: :sucursal_0, :sucursal_1, ...
            sucursal_placeholders = ", ".join([f":sucursal_{i}" for i in range(len(sucursales))])
            where_clause += f" AND sucursal IN ({sucursal_placeholders})"
            for i, suc in enumerate(sucursales):
                params[f"sucursal_{i}"] = suc

    if vendedor:
        vendedores = [v.strip() for v in vendedor.split(",") if v.strip()]
        if vendedores:
            # Crear placeholders dinámicos: :vendedor_0, :vendedor_1, ...
            vendedor_placeholders = ", ".join([f":vendedor_{i}" for i in range(len(vendedores))])
            where_clause += f" AND vendedor IN ({vendedor_placeholders})"
            for i, vend in enumerate(vendedores):
                params[f"vendedor_{i}"] = vend

    # Query única con GROUPING SETS para stats totales, por sucursal y por vendedor
    combined_query = f"""
    SELECT
        sucursal,
        vendedor,
        GROUPING(sucursal) as is_sucursal_total,
        GROUPING(vendedor) as is_vendedor_total,
        COUNT(*) as total_ventas,
        COUNT(*) FILTER (WHERE costo_total = 0 OR costo_total IS NULL) as productos_sin_costo,
        COALESCE(SUM(cantidad * signo), 0) as total_unidades,
        COALESCE(SUM(monto_total * signo), 0) as monto_total_sin_iva,
        COALESCE(SUM(monto_con_iva * signo), 0) as monto_total_con_iva,
        COALESCE(SUM(costo_total * signo), 0) as costo_total,
        COALESCE(SUM(comision_monto * signo), 0) as comision_total,
        COALESCE(SUM(ganancia * signo), 0) as ganancia_total,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN monto_total * signo ELSE 0 END), 0) as monto_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN monto_con_iva * signo ELSE 0 END), 0) as monto_con_costo_con_iva,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN costo_total * signo ELSE 0 END), 0) as costo_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN comision_monto * signo ELSE 0 END), 0) as comision_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN ganancia * signo ELSE 0 END), 0) as ganancia_con_costo
    FROM ventas_tienda_nube_metricas
    {where_clause}
    AND {metrica_presente("ventas_tienda_nube_metricas")}
    GROUP BY GROUPING SETS (
        (),
        (sucursal),
        (vendedor)
    )
    """

    results = db.execute(text(combined_query), params).fetchall()

    # Inicializar variables
    total_ventas = 0
    productos_sin_costo = 0
    total_unidades = 0.0
    monto_con_costo = 0.0
    monto_con_costo_con_iva = 0.0
    costo_con_costo = 0.0
    comision_con_costo = 0.0
    ganancia_con_costo = 0.0
    sucursales_dict = {}
    vendedores_dict = {}

    for row in results:
        # Row con ambos GROUPING = 1 es el total general
        if row.is_sucursal_total == 1 and row.is_vendedor_total == 1:
            total_ventas = row.total_ventas or 0
            productos_sin_costo = row.productos_sin_costo or 0
            total_unidades = float(row.total_unidades or 0)
            monto_con_costo = float(row.monto_con_costo or 0)
            monto_con_costo_con_iva = float(row.monto_con_costo_con_iva or 0)
            costo_con_costo = float(row.costo_con_costo or 0)
            comision_con_costo = float(row.comision_con_costo or 0)
            ganancia_con_costo = float(row.ganancia_con_costo or 0)
        # Row con is_sucursal_total = 0 es agrupado por sucursal
        elif row.is_sucursal_total == 0 and row.is_vendedor_total == 1:
            if row.sucursal:
                sucursales_dict[row.sucursal] = {
                    "ventas": row.total_ventas,
                    "unidades": float(row.total_unidades or 0),
                    "monto": float(row.monto_total_sin_iva or 0),
                }
        # Row con is_vendedor_total = 0 es agrupado por vendedor
        elif row.is_sucursal_total == 1 and row.is_vendedor_total == 0:
            if row.vendedor:
                vendedores_dict[row.vendedor] = {
                    "ventas": row.total_ventas,
                    "unidades": float(row.total_unidades or 0),
                    "monto": float(row.monto_total_sin_iva or 0),
                }

    # Calcular markup promedio: ganancia / costo
    markup_promedio = None
    if costo_con_costo > 0:
        markup_promedio = ganancia_con_costo / costo_con_costo

    # Obtener comisión de TN vigente (para mostrar el %)
    fecha_desde = datetime.strptime(from_date, "%Y-%m-%d").date()
    comision_tn_pct = get_comision_tienda_nube(db, fecha_desde)

    # Monto limpio = monto - comisión
    monto_limpio_total = monto_con_costo - comision_con_costo

    # Obtener listas completas de sucursales y vendedores disponibles (sin filtro)
    sucursales_disponibles_query = f"""
    SELECT DISTINCT sucursal
    FROM ventas_tienda_nube_metricas
    WHERE fecha_venta BETWEEN :from_date AND :to_date
        AND {metrica_presente("ventas_tienda_nube_metricas")}
        AND sucursal IS NOT NULL
    ORDER BY sucursal
    """
    sucursales_disponibles = [
        r.sucursal
        for r in db.execute(
            text(sucursales_disponibles_query), {"from_date": from_date, "to_date": to_date + " 23:59:59"}
        ).fetchall()
    ]

    vendedores_disponibles_query = f"""
    SELECT DISTINCT vendedor
    FROM ventas_tienda_nube_metricas
    WHERE fecha_venta BETWEEN :from_date AND :to_date
        AND {metrica_presente("ventas_tienda_nube_metricas")}
        AND vendedor IS NOT NULL
    ORDER BY vendedor
    """
    vendedores_disponibles = [
        r.vendedor
        for r in db.execute(
            text(vendedores_disponibles_query), {"from_date": from_date, "to_date": to_date + " 23:59:59"}
        ).fetchall()
    ]

    return {
        "total_ventas": total_ventas,
        "total_unidades": total_unidades,
        "monto_total_sin_iva": monto_con_costo,
        "monto_total_con_iva": monto_con_costo_con_iva,
        "comision_tn_porcentaje": comision_tn_pct,
        "comision_tn_total": comision_con_costo,
        "monto_limpio_total": monto_limpio_total,
        "costo_total": costo_con_costo,
        "ganancia_total": ganancia_con_costo,
        "markup_promedio": markup_promedio,
        "productos_sin_costo": productos_sin_costo,
        "por_sucursal": sucursales_dict,
        "por_vendedor": vendedores_dict,
        "sucursales_disponibles": sucursales_disponibles,
        "vendedores_disponibles": vendedores_disponibles,
    }


@router.get("/ventas-tienda-nube/operaciones", response_model=List[OperacionTiendaNubeResponse])
@_sin_costo(List[OperacionTiendaNubeResponse])
def get_operaciones_tn_desde_metricas(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursal"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedor"),
    marca: Optional[str] = Query(None, description="Filtrar por marca"),
    solo_sin_costo: bool = Query(False, description="Solo mostrar operaciones sin costo"),
    search: Optional[str] = Query(None, description="Buscar en código, descripción o cliente"),
    limit: int = Query(1000, le=50000, description="Límite de resultados"),
    offset: int = Query(0, description="Offset para paginación"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene operaciones desde la tabla de métricas pre-calculadas.
    Más rápido que el endpoint original y devuelve metrica_id para edición.
    Soporta paginación server-side con limit/offset.
    """
    # Construir query con filtros opcionales
    where_clauses = ["m.fecha_venta BETWEEN :from_date AND :to_date"]
    params = {"from_date": from_date, "to_date": to_date + " 23:59:59", "limit": limit, "offset": offset}

    if sucursal:
        where_clauses.append("m.sucursal = :sucursal")
        params["sucursal"] = sucursal
    if vendedor:
        where_clauses.append("m.vendedor = :vendedor")
        params["vendedor"] = vendedor
    if marca:
        where_clauses.append("m.marca = :marca")
        params["marca"] = marca
    if solo_sin_costo:
        where_clauses.append("(m.costo_total IS NULL OR m.costo_total = 0)")
    if search:
        # Buscar en código, descripción o cliente (case-insensitive)
        where_clauses.append("""(
            LOWER(COALESCE(o.codigo, m.codigo)) LIKE LOWER(:search) OR
            LOWER(COALESCE(o.descripcion, m.descripcion)) LIKE LOWER(:search) OR
            LOWER(COALESCE(o.cliente, tc.cust_name, m.cliente)) LIKE LOWER(:search)
        )""")
        params["search"] = f"%{search}%"

    where_sql = " AND ".join([*where_clauses, metrica_presente("m")])  # gone from GBP: hidden (§7.2)

    query = f"""
    SELECT
        m.id as metrica_id,
        m.it_transaction as id_operacion,
        m.sucursal,
        COALESCE(o.cliente, tc.cust_name, m.cliente) as cliente,
        m.vendedor,
        m.fecha_venta as fecha,
        m.tipo_comprobante,
        m.numero_comprobante,
        COALESCE(o.marca, m.marca) as marca,
        COALESCE(o.categoria, m.categoria) as categoria,
        COALESCE(o.subcategoria, m.subcategoria) as subcategoria,
        COALESCE(o.codigo, m.codigo) as codigo,
        COALESCE(o.descripcion, m.descripcion) as descripcion,
        COALESCE(o.cantidad, m.cantidad) as cantidad,
        COALESCE(o.precio_unitario, m.monto_unitario) as precio_unitario_sin_iva,
        m.iva_porcentaje,
        COALESCE(o.precio_unitario * COALESCE(o.cantidad, m.cantidad), m.monto_total) as precio_final_sin_iva,
        m.monto_iva,
        m.monto_con_iva as precio_final_con_iva,
        COALESCE(o.costo_unitario, m.costo_unitario) as costo_unitario,
        COALESCE(o.costo_unitario * COALESCE(o.cantidad, m.cantidad), m.costo_total) as costo_pesos_sin_iva,
        m.comision_porcentaje,
        m.comision_monto,
        m.markup_porcentaje as markup,
        m.ganancia,
        m.signo
    FROM ventas_tienda_nube_metricas m
    LEFT JOIN tb_customer tc ON tc.cust_id = m.cust_id AND tc.comp_id = 1
    LEFT JOIN ventas_tienda_nube_override o ON o.it_transaction = m.it_transaction
    WHERE {where_sql}
    ORDER BY m.fecha_venta DESC, m.it_transaction
    LIMIT :limit OFFSET :offset
    """

    result = db.execute(text(query), params).fetchall()

    return [
        {
            "metrica_id": r.metrica_id,
            "id_operacion": r.id_operacion,
            "sucursal": r.sucursal,
            "cliente": r.cliente,
            "vendedor": r.vendedor,
            "fecha": r.fecha.isoformat() if r.fecha else None,
            "tipo_comprobante": r.tipo_comprobante,
            "numero_comprobante": r.numero_comprobante,
            "marca": r.marca,
            "categoria": r.categoria,
            "subcategoria": r.subcategoria,
            "codigo_item": r.codigo,
            "descripcion": r.descripcion,
            "cantidad": float(r.cantidad) if r.cantidad else 0,
            "precio_unitario_sin_iva": float(r.precio_unitario_sin_iva) if r.precio_unitario_sin_iva else 0,
            "iva_porcentaje": float(r.iva_porcentaje) if r.iva_porcentaje else 21,
            "precio_final_sin_iva": float(r.precio_final_sin_iva) if r.precio_final_sin_iva else 0,
            "monto_iva": float(r.monto_iva) if r.monto_iva else 0,
            "precio_final_con_iva": float(r.precio_final_con_iva) if r.precio_final_con_iva else 0,
            "costo_unitario": float(r.costo_unitario) if r.costo_unitario is not None else None,
            "costo_pesos_sin_iva": float(r.costo_pesos_sin_iva) if r.costo_pesos_sin_iva is not None else None,
            "comision_tn_porcentaje": float(r.comision_porcentaje) if r.comision_porcentaje else 0,
            "comision_tn_pesos": float(r.comision_monto) if r.comision_monto else 0,
            "markup": float(r.markup) / 100 if r.markup else None,  # Convertir a decimal (0.15 en lugar de 15%)
            "ganancia": float(r.ganancia) if r.ganancia is not None else None,
            "signo": r.signo,
        }
        for r in result
    ]


@router.get("/ventas-tienda-nube/operaciones/count", response_model=CountResponse)
def get_operaciones_tn_count(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursal"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedor"),
    marca: Optional[str] = Query(None, description="Filtrar por marca"),
    solo_sin_costo: bool = Query(False, description="Solo mostrar operaciones sin costo"),
    search: Optional[str] = Query(None, description="Buscar en código, descripción o cliente"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Cuenta el total de operaciones de Tienda Nube que coinciden con los filtros.
    Usado para paginación clásica.
    """
    # Construir query con filtros opcionales (misma lógica que get_operaciones)
    where_clauses = ["m.fecha_venta BETWEEN :from_date AND :to_date"]
    params = {"from_date": from_date, "to_date": to_date + " 23:59:59"}

    if sucursal:
        where_clauses.append("m.sucursal = :sucursal")
        params["sucursal"] = sucursal
    if vendedor:
        where_clauses.append("m.vendedor = :vendedor")
        params["vendedor"] = vendedor
    if marca:
        where_clauses.append("m.marca = :marca")
        params["marca"] = marca
    if solo_sin_costo:
        where_clauses.append("(m.costo_total IS NULL OR m.costo_total = 0)")
    if search:
        where_clauses.append("""(
            LOWER(COALESCE(o.codigo, m.codigo)) LIKE LOWER(:search) OR
            LOWER(COALESCE(o.descripcion, m.descripcion)) LIKE LOWER(:search) OR
            LOWER(COALESCE(o.cliente, tc.cust_name, m.cliente)) LIKE LOWER(:search)
        )""")
        params["search"] = f"%{search}%"

    where_sql = " AND ".join([*where_clauses, metrica_presente("m")])  # gone from GBP: hidden (§7.2)

    query = f"""
    SELECT COUNT(*) as total
    FROM ventas_tienda_nube_metricas m
    LEFT JOIN tb_customer tc ON tc.cust_id = m.cust_id AND tc.comp_id = 1
    LEFT JOIN ventas_tienda_nube_override o ON o.it_transaction = m.it_transaction
    WHERE {where_sql}
    """

    result = db.execute(text(query), params).fetchone()
    return {"total": result.total if result else 0}


@router.get("/ventas-tienda-nube/por-marca", response_model=List[VentaTiendaNubePorMarcaResponse])
@_sin_costo(List[VentaTiendaNubePorMarcaResponse])
def get_ventas_tienda_nube_por_marca(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    limit: int = Query(50, le=200, description="Límite de resultados"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursales (separadas por coma)"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedores (separados por coma)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas de Tienda Nube agrupadas por marca.
    Usa la tabla de métricas pre-calculadas para mayor performance.
    """
    # Construir cláusula WHERE dinámica
    where_clause = "WHERE fecha_venta BETWEEN :from_date AND :to_date"
    params = {"from_date": from_date, "to_date": to_date + " 23:59:59", "limit": limit}

    if sucursal:
        sucursales = [s.strip() for s in sucursal.split(",") if s.strip()]
        if sucursales:
            # Crear placeholders dinámicos: :sucursal_0, :sucursal_1, ...
            sucursal_placeholders = ", ".join([f":sucursal_{i}" for i in range(len(sucursales))])
            where_clause += f" AND sucursal IN ({sucursal_placeholders})"
            for i, suc in enumerate(sucursales):
                params[f"sucursal_{i}"] = suc

    if vendedor:
        vendedores = [v.strip() for v in vendedor.split(",") if v.strip()]
        if vendedores:
            # Crear placeholders dinámicos: :vendedor_0, :vendedor_1, ...
            vendedor_placeholders = ", ".join([f":vendedor_{i}" for i in range(len(vendedores))])
            where_clause += f" AND vendedor IN ({vendedor_placeholders})"
            for i, vend in enumerate(vendedores):
                params[f"vendedor_{i}"] = vend

    query = f"""
    SELECT
        marca,
        COUNT(*) as total_ventas,
        COALESCE(SUM(cantidad * signo), 0) as unidades_vendidas,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN monto_total * signo ELSE 0 END), 0) as monto_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN costo_total * signo ELSE 0 END), 0) as costo_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN ganancia * signo ELSE 0 END), 0) as ganancia_con_costo
    FROM ventas_tienda_nube_metricas
    {where_clause}
    AND {metrica_presente("ventas_tienda_nube_metricas")}
    GROUP BY marca
    ORDER BY monto_con_costo DESC
    LIMIT :limit
    """

    result = db.execute(text(query), params).fetchall()

    marcas = []
    for r in result:
        monto_con_costo = float(r.monto_con_costo or 0)
        costo_con_costo = float(r.costo_con_costo or 0)
        ganancia_con_costo = float(r.ganancia_con_costo or 0)
        # Markup = ganancia / costo
        markup = (ganancia_con_costo / costo_con_costo) if costo_con_costo > 0 else None
        marcas.append(
            {
                "marca": r.marca,
                "total_ventas": r.total_ventas,
                "unidades_vendidas": Decimal(str(r.unidades_vendidas or 0)),
                "monto_sin_iva": Decimal(str(monto_con_costo)),
                "costo_total": Decimal(str(costo_con_costo)),
                "markup_promedio": Decimal(str(markup)) if markup is not None else None,
            }
        )
    return marcas


@router.get("/ventas-tienda-nube/top-productos")
@_sin_costo()
def get_top_productos_tienda_nube(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    limit: int = Query(20, le=100, description="Límite de resultados"),
    sucursal: Optional[str] = Query(None, description="Filtrar por sucursales (separadas por coma)"),
    vendedor: Optional[str] = Query(None, description="Filtrar por vendedores (separados por coma)"),
    orden: str = Query("unidades", description="Ordenar por: 'unidades' o 'facturacion'"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene los productos más vendidos en Tienda Nube.
    Parámetro 'orden': 'unidades' ordena por cantidad vendida, 'facturacion' por monto total.
    Usa la tabla de métricas pre-calculadas para mayor performance.
    """
    # Construir cláusula WHERE dinámica
    where_clause = "WHERE fecha_venta BETWEEN :from_date AND :to_date AND item_id IS NOT NULL"
    params = {"from_date": from_date, "to_date": to_date + " 23:59:59", "limit": limit}

    if sucursal:
        sucursales = [s.strip() for s in sucursal.split(",") if s.strip()]
        if sucursales:
            # Crear placeholders dinámicos: :sucursal_0, :sucursal_1, ...
            sucursal_placeholders = ", ".join([f":sucursal_{i}" for i in range(len(sucursales))])
            where_clause += f" AND sucursal IN ({sucursal_placeholders})"
            for i, suc in enumerate(sucursales):
                params[f"sucursal_{i}"] = suc

    if vendedor:
        vendedores = [v.strip() for v in vendedor.split(",") if v.strip()]
        if vendedores:
            # Crear placeholders dinámicos: :vendedor_0, :vendedor_1, ...
            vendedor_placeholders = ", ".join([f":vendedor_{i}" for i in range(len(vendedores))])
            where_clause += f" AND vendedor IN ({vendedor_placeholders})"
            for i, vend in enumerate(vendedores):
                params[f"vendedor_{i}"] = vend

    order_column = "monto_total" if orden == "facturacion" else "unidades_vendidas"
    query = f"""
    SELECT
        item_id,
        TRIM(codigo) AS codigo,
        descripcion,
        marca,
        COALESCE(SUM(cantidad * signo), 0) as unidades_vendidas,
        COALESCE(SUM(monto_total * signo), 0) as monto_total,
        COUNT(*) as cantidad_operaciones
    FROM ventas_tienda_nube_metricas
    {where_clause}
    AND {metrica_presente("ventas_tienda_nube_metricas")}
    GROUP BY item_id, TRIM(codigo), descripcion, marca
    ORDER BY {order_column} DESC
    LIMIT :limit
    """

    result = db.execute(text(query), params).fetchall()

    return [
        {
            "item_id": r.item_id,
            "codigo": r.codigo,
            "descripcion": r.descripcion,
            "marca": r.marca,
            "unidades_vendidas": float(r.unidades_vendidas or 0),
            "monto_total": float(r.monto_total or 0),
            "cantidad_operaciones": r.cantidad_operaciones,
        }
        for r in result
    ]


@router.get("/ventas-tienda-nube/por-categoria")
@_sin_costo()
def get_ventas_tienda_nube_por_categoria(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    limit: int = Query(50, le=200, description="Límite de resultados"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas de Tienda Nube agrupadas por categoría.
    Usa la tabla de métricas pre-calculadas para mayor performance.
    """
    query = f"""
    SELECT
        categoria,
        COUNT(*) as total_ventas,
        COALESCE(SUM(cantidad * signo), 0) as unidades_vendidas,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN monto_total * signo ELSE 0 END), 0) as monto_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN costo_total * signo ELSE 0 END), 0) as costo_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN ganancia * signo ELSE 0 END), 0) as ganancia_con_costo
    FROM ventas_tienda_nube_metricas
    WHERE fecha_venta BETWEEN :from_date AND :to_date
      AND {metrica_presente("ventas_tienda_nube_metricas")}
      AND categoria IS NOT NULL
    GROUP BY categoria
    ORDER BY monto_con_costo DESC
    LIMIT :limit
    """

    result = db.execute(
        text(query), {"from_date": from_date, "to_date": to_date + " 23:59:59", "limit": limit}
    ).fetchall()

    return [
        {
            "categoria": r.categoria,
            "total_ventas": r.total_ventas,
            "unidades_vendidas": float(r.unidades_vendidas or 0),
            "monto_total": float(r.monto_con_costo or 0),
            "costo_total": float(r.costo_con_costo or 0),
            "markup": (float(r.ganancia_con_costo or 0) / float(r.costo_con_costo))
            if float(r.costo_con_costo or 0) > 0
            else None,
        }
        for r in result
    ]


@router.get("/ventas-tienda-nube/por-subcategoria")
@_sin_costo()
def get_ventas_tienda_nube_por_subcategoria(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    categoria: Optional[str] = Query(None, description="Filtrar por categoría"),
    limit: int = Query(50, le=200, description="Límite de resultados"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas de Tienda Nube agrupadas por subcategoría.
    Usa la tabla de métricas pre-calculadas para mayor performance.
    """
    # Construir filtro de categoría de forma segura
    where_clauses = ["fecha_venta BETWEEN :from_date AND :to_date", "subcategoria IS NOT NULL"]
    params = {"from_date": from_date, "to_date": to_date + " 23:59:59", "limit": limit}

    if categoria:
        where_clauses.append("categoria = :categoria")
        params["categoria"] = categoria

    where_sql = " AND ".join(
        [*where_clauses, metrica_presente("ventas_tienda_nube_metricas")]
    )  # gone from GBP: hidden (§7.2)

    query = f"""
    SELECT
        subcategoria,
        categoria,
        COUNT(*) as total_ventas,
        COALESCE(SUM(cantidad * signo), 0) as unidades_vendidas,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN monto_total * signo ELSE 0 END), 0) as monto_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN costo_total * signo ELSE 0 END), 0) as costo_con_costo,
        COALESCE(SUM(CASE WHEN costo_total > 0 THEN ganancia * signo ELSE 0 END), 0) as ganancia_con_costo
    FROM ventas_tienda_nube_metricas
    WHERE {where_sql}
    GROUP BY subcategoria, categoria
    ORDER BY monto_con_costo DESC
    LIMIT :limit
    """

    result = db.execute(text(query), params).fetchall()

    return [
        {
            "subcategoria": r.subcategoria,
            "categoria": r.categoria,
            "total_ventas": r.total_ventas,
            "unidades_vendidas": float(r.unidades_vendidas or 0),
            "monto_total": float(r.monto_con_costo or 0),
            "costo_total": float(r.costo_con_costo or 0),
            "markup": (float(r.ganancia_con_costo or 0) / float(r.costo_con_costo))
            if float(r.costo_con_costo or 0) > 0
            else None,
        }
        for r in result
    ]


# ============================================================================
# Endpoints para actualización de métricas
# ============================================================================


# A manual cost is above zero (an unknown cost is NULL, never 0) and finite; `motivo` is the optional reason the audit
# row keeps (`auditoria.comentario`). Owner L0212-gbp-14 covers TN like por fuera: `ventas.editar_costo` + audit.
_MOTIVO = Field(None, max_length=costo_manual.MOTIVO_MAX)


class ActualizarCostoTNRequest(BaseModel):
    """Request para actualizar el costo de una operación de TN"""

    costo_unitario: float = Field(gt=0, allow_inf_nan=False)
    motivo: Optional[str] = _MOTIVO


class ActualizarMetricaTNRequest(BaseModel):
    """Request para actualizar campos de una métrica de TN"""

    costo_unitario: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    marca: Optional[str] = None
    categoria: Optional[str] = None
    subcategoria: Optional[str] = None
    descripcion: Optional[str] = None
    codigo: Optional[str] = None
    motivo: Optional[str] = _MOTIVO


def _aplicar_costo_metrica_tn(db: Session, metrica, costo: float, usuario_id: int, motivo: Optional[str]) -> None:
    """Set a manual unit cost on a TN metric row and recompute costo_total, ganancia (minus the commission) and
    markup; the audit row goes in the same transaction (ventas.editar_costo). No commit."""
    antes = {
        "costo_unitario": costo_manual.monto(metrica.costo_unitario),
        "costo_total": costo_manual.monto(metrica.costo_total),
    }
    costo_unitario = Decimal(str(costo))
    cantidad = metrica.cantidad or Decimal("1")
    monto_total = metrica.monto_total or Decimal("0")
    comision_monto = metrica.comision_monto or Decimal("0")

    costo_total = costo_unitario * cantidad
    # Ganancia = monto - costo - comisión
    ganancia = monto_total - costo_total - comision_monto
    # Markup = (monto / (costo + comisión)) - 1
    markup_porcentaje = None
    base_costo = costo_total + comision_monto
    if base_costo > 0:
        markup_porcentaje = ((monto_total / base_costo) - 1) * 100

    metrica.costo_unitario = costo_unitario
    metrica.costo_total = costo_total
    metrica.ganancia = ganancia
    metrica.markup_porcentaje = Decimal(str(markup_porcentaje)) if markup_porcentaje is not None else None
    metrica.moneda_costo = "ARS"
    metrica.costo_manual = True  # no automatic re-cost overwrites it (cron, costo SI, Costo D)
    costo_manual.auditar(
        db,
        usuario_id=usuario_id,
        venta={
            "origen": "tn_metrica",
            "metrica_id": metrica.id,
            "it_transaction": metrica.it_transaction,
            "tipo_comprobante": metrica.tipo_comprobante,
            "numero_comprobante": metrica.numero_comprobante,
        },
        item_id=metrica.item_id,
        antes=antes,
        despues={"costo_unitario": costo_manual.monto(costo_unitario), "costo_total": costo_manual.monto(costo_total)},
        motivo=motivo,
    )


@router.put("/ventas-tienda-nube/metricas/{metrica_id}/costo")
@_sin_costo()
def actualizar_costo_operacion_tn(
    metrica_id: int,
    request: ActualizarCostoTNRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Actualiza el costo unitario de una operación de Tienda Nube.
    Recalcula automáticamente: costo_total, ganancia, markup_porcentaje.
    Requiere `ventas.editar_costo` y deja una fila en `auditoria` en la misma transacción.
    """
    from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
    from fastapi import HTTPException

    costo_manual.exigir_permiso(db, current_user)

    metrica = db.query(VentaTiendaNubeMetrica).filter(VentaTiendaNubeMetrica.id == metrica_id).first()

    if not metrica:
        raise HTTPException(status_code=404, detail="Operación no encontrada")

    _aplicar_costo_metrica_tn(db, metrica, request.costo_unitario, current_user.id, request.motivo)
    db.commit()
    db.refresh(metrica)

    return {
        "success": True,
        "id": metrica.id,
        "costo_unitario": float(metrica.costo_unitario),
        "costo_total": float(metrica.costo_total),
        "ganancia": float(metrica.ganancia),
        "markup_porcentaje": float(metrica.markup_porcentaje) if metrica.markup_porcentaje else None,
    }


@router.patch("/ventas-tienda-nube/metricas/{metrica_id}")
@_sin_costo()
def actualizar_metrica_tn(
    metrica_id: int,
    request: ActualizarMetricaTNRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Actualiza campos de una métrica de venta de Tienda Nube.
    Permite actualizar: costo_unitario, marca, categoria, subcategoria, descripcion, codigo.
    Si se actualiza el costo, recalcula automáticamente: costo_total, ganancia, markup_porcentaje; el costo requiere
    `ventas.editar_costo` y deja una fila en `auditoria` en la misma transacción. Los demás campos requieren
    `ventas_tn.editar_overrides`.
    """
    from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
    from fastapi import HTTPException

    if request.costo_unitario is not None:
        costo_manual.exigir_permiso(db, current_user)
    _exigir_editar_overrides(db, current_user, request)

    metrica = db.query(VentaTiendaNubeMetrica).filter(VentaTiendaNubeMetrica.id == metrica_id).first()

    if not metrica:
        raise HTTPException(status_code=404, detail="Operación no encontrada")

    campos_actualizados = []

    # Actualizar campos de texto si se proporcionan
    if request.marca is not None:
        metrica.marca = request.marca
        campos_actualizados.append("marca")

    if request.categoria is not None:
        metrica.categoria = request.categoria
        campos_actualizados.append("categoria")

    if request.subcategoria is not None:
        metrica.subcategoria = request.subcategoria
        campos_actualizados.append("subcategoria")

    if request.descripcion is not None:
        metrica.descripcion = request.descripcion
        campos_actualizados.append("descripcion")

    if request.codigo is not None:
        metrica.codigo = request.codigo
        campos_actualizados.append("codigo")

    # Actualizar costo y recalcular
    if request.costo_unitario is not None:
        _aplicar_costo_metrica_tn(db, metrica, request.costo_unitario, current_user.id, request.motivo)
        campos_actualizados.append("costo_unitario")

    if not campos_actualizados:
        raise HTTPException(status_code=400, detail="No se proporcionaron campos para actualizar")

    db.commit()
    db.refresh(metrica)

    return {
        "success": True,
        "id": metrica.id,
        "campos_actualizados": campos_actualizados,
        "metrica": {
            "codigo": metrica.codigo,
            "descripcion": metrica.descripcion,
            "marca": metrica.marca,
            "categoria": metrica.categoria,
            "subcategoria": metrica.subcategoria,
            "costo_unitario": float(metrica.costo_unitario) if metrica.costo_unitario else None,
            "costo_total": float(metrica.costo_total) if metrica.costo_total else None,
            "ganancia": float(metrica.ganancia) if metrica.ganancia else None,
            "markup_porcentaje": float(metrica.markup_porcentaje) if metrica.markup_porcentaje else None,
        },
    }


@router.get("/ventas-tienda-nube/metricas/{metrica_id}")
@_sin_costo()
def get_metrica_detalle_tn(
    metrica_id: int, db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)
):
    """
    Obtiene el detalle de una métrica específica de Tienda Nube.
    """
    from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
    from fastapi import HTTPException

    metrica = db.query(VentaTiendaNubeMetrica).filter(VentaTiendaNubeMetrica.id == metrica_id).first()

    if not metrica:
        raise HTTPException(status_code=404, detail="Operación no encontrada")

    return {
        "id": metrica.id,
        "it_transaction": metrica.it_transaction,
        "item_id": metrica.item_id,
        "codigo": metrica.codigo,
        "descripcion": metrica.descripcion,
        "marca": metrica.marca,
        "categoria": metrica.categoria,
        "subcategoria": metrica.subcategoria,
        "cantidad": float(metrica.cantidad) if metrica.cantidad else 0,
        "monto_unitario": float(metrica.monto_unitario) if metrica.monto_unitario else 0,
        "monto_total": float(metrica.monto_total) if metrica.monto_total else 0,
        "costo_unitario": float(metrica.costo_unitario) if metrica.costo_unitario is not None else None,
        "costo_total": float(metrica.costo_total) if metrica.costo_total is not None else None,
        "comision_porcentaje": float(metrica.comision_porcentaje) if metrica.comision_porcentaje else 0,
        "comision_monto": float(metrica.comision_monto) if metrica.comision_monto else 0,
        "ganancia": float(metrica.ganancia) if metrica.ganancia is not None else None,
        "markup_porcentaje": float(metrica.markup_porcentaje) if metrica.markup_porcentaje else None,
        "moneda_costo": metrica.moneda_costo,
        "fecha_venta": metrica.fecha_venta.isoformat() if metrica.fecha_venta else None,
    }


# ============================================================================
# Endpoints para método de pago
# ============================================================================


class MetodoPagoRequest(BaseModel):
    it_transaction: int
    metodo_pago: str  # 'efectivo' o 'tarjeta'


class MetodoPagoBulkRequest(BaseModel):
    operaciones: List[MetodoPagoRequest]


@router.get("/ventas-tienda-nube/metodos-pago")
def get_metodos_pago_tn(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene los métodos de pago guardados para operaciones TN en un período.
    Devuelve un diccionario con it_transaction como clave y metodo_pago como valor.
    """
    from app.models.metodo_pago_tn import MetodoPagoTN

    # Obtener it_transactions del período desde la tabla de métricas
    metricas_query = f"""
    SELECT it_transaction FROM ventas_tienda_nube_metricas
    WHERE fecha_venta BETWEEN :from_date AND :to_date
        AND {metrica_presente("ventas_tienda_nube_metricas")}
    """
    metricas_result = db.execute(
        text(metricas_query), {"from_date": from_date, "to_date": to_date + " 23:59:59"}
    ).fetchall()

    it_transactions = [r.it_transaction for r in metricas_result]

    if not it_transactions:
        return {}

    # Obtener métodos de pago guardados
    metodos = db.query(MetodoPagoTN).filter(MetodoPagoTN.it_transaction.in_(it_transactions)).all()

    return {m.it_transaction: m.metodo_pago for m in metodos}


@router.post("/ventas-tienda-nube/metodo-pago", dependencies=[Depends(require_permiso(EDITAR_OVERRIDES_TN))])
def set_metodo_pago_tn(
    request: MetodoPagoRequest, db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)
):
    """
    Guarda o actualiza el método de pago para una operación TN.
    """
    from app.models.metodo_pago_tn import MetodoPagoTN
    from fastapi import HTTPException

    if request.metodo_pago not in ["efectivo", "tarjeta"]:
        raise HTTPException(status_code=400, detail="Método de pago debe ser 'efectivo' o 'tarjeta'")

    # Buscar si ya existe
    metodo_existente = db.query(MetodoPagoTN).filter(MetodoPagoTN.it_transaction == request.it_transaction).first()

    if metodo_existente:
        metodo_existente.metodo_pago = request.metodo_pago
        metodo_existente.usuario_id = current_user.id if hasattr(current_user, "id") else None
    else:
        nuevo_metodo = MetodoPagoTN(
            it_transaction=request.it_transaction,
            metodo_pago=request.metodo_pago,
            usuario_id=current_user.id if hasattr(current_user, "id") else None,
        )
        db.add(nuevo_metodo)

    db.commit()

    return {"success": True, "it_transaction": request.it_transaction, "metodo_pago": request.metodo_pago}


@router.post("/ventas-tienda-nube/metodos-pago/bulk", dependencies=[Depends(require_permiso(EDITAR_OVERRIDES_TN))])
def set_metodos_pago_bulk_tn(
    request: MetodoPagoBulkRequest, db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)
):
    """
    Guarda o actualiza métodos de pago para múltiples operaciones TN.
    """
    from app.models.metodo_pago_tn import MetodoPagoTN

    actualizados = 0
    creados = 0

    for op in request.operaciones:
        if op.metodo_pago not in ["efectivo", "tarjeta"]:
            continue

        metodo_existente = db.query(MetodoPagoTN).filter(MetodoPagoTN.it_transaction == op.it_transaction).first()

        if metodo_existente:
            if metodo_existente.metodo_pago != op.metodo_pago:
                metodo_existente.metodo_pago = op.metodo_pago
                metodo_existente.usuario_id = current_user.id if hasattr(current_user, "id") else None
                actualizados += 1
        else:
            nuevo_metodo = MetodoPagoTN(
                it_transaction=op.it_transaction,
                metodo_pago=op.metodo_pago,
                usuario_id=current_user.id if hasattr(current_user, "id") else None,
            )
            db.add(nuevo_metodo)
            creados += 1

    db.commit()

    return {"success": True, "actualizados": actualizados, "creados": creados}


def get_comision_tienda_nube_tarjeta(db: Session, fecha: date = None) -> float:
    """Obtiene la comisión de Tienda Nube para tarjeta vigente para una fecha"""
    if fecha is None:
        fecha = date.today()

    constants = (
        db.query(PricingConstants)
        .filter(
            and_(
                PricingConstants.fecha_desde <= fecha,
                or_(PricingConstants.fecha_hasta.is_(None), PricingConstants.fecha_hasta >= fecha),
            )
        )
        .order_by(PricingConstants.fecha_desde.desc())
        .first()
    )

    if constants and constants.comision_tienda_nube_tarjeta is not None:
        return float(constants.comision_tienda_nube_tarjeta)
    return 3.0  # Default 3%


# ============================================================================
# Override de datos de ventas (marca, categoría, subcategoría)
# ============================================================================


class VentaOverrideRequest(BaseModel):
    """Request para actualizar datos de una venta"""

    it_transaction: int
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None
    categoria: Optional[str] = None
    subcategoria: Optional[str] = None
    cliente: Optional[str] = None
    cantidad: Optional[Decimal] = None
    precio_unitario: Optional[Decimal] = None
    costo_unitario: Optional[Decimal] = Field(None, gt=0, allow_inf_nan=False)
    motivo: Optional[str] = _MOTIVO


def _auditar_override_tn(
    db: Session,
    usuario_id: int,
    it_transaction: int,
    antes: Optional[Decimal],
    despues: Optional[Decimal],
    motivo: Optional[str],
) -> None:
    """The audit row of a manual cost set on / removed from a TN sale's override (no commit)."""
    from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica

    item_id = (
        db.query(VentaTiendaNubeMetrica.item_id)
        .filter(VentaTiendaNubeMetrica.it_transaction == it_transaction)
        .scalar()
    )
    costo_manual.auditar(
        db,
        usuario_id=usuario_id,
        venta={"origen": "tn_override", "it_transaction": it_transaction},
        item_id=item_id,
        antes={"costo_unitario": costo_manual.monto(antes)},
        despues={"costo_unitario": costo_manual.monto(despues)},
        motivo=motivo,
    )


class VentaOverrideResponse(BaseModel):
    """Response de override"""

    it_transaction: int
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None
    categoria: Optional[str] = None
    subcategoria: Optional[str] = None
    cliente: Optional[str] = None
    cantidad: Optional[Decimal] = None
    precio_unitario: Optional[Decimal] = None
    costo_unitario: Optional[Decimal] = None


@router.get("/ventas-tienda-nube/jerarquia-productos")
def get_jerarquia_productos_tn(db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    """
    Obtiene la jerarquía de productos (marca -> categoría -> subcategoría)
    para los selects dependientes en el frontend.

    Retorna: { "MARCA": { "CATEGORIA": ["SUBCAT1", "SUBCAT2", ...] } }
    """
    from collections import defaultdict

    # productos_erp tiene subcategoria_id (integer), necesitamos JOIN con tb_subcategory
    query = text("""
        SELECT DISTINCT
            pe.marca,
            pe.categoria,
            ts.subcat_desc as subcategoria
        FROM productos_erp pe
        LEFT JOIN tb_subcategory ts ON pe.subcategoria_id = ts.subcat_id
        WHERE pe.marca IS NOT NULL AND pe.categoria IS NOT NULL
        ORDER BY pe.marca, pe.categoria, ts.subcat_desc
    """)

    result = db.execute(query).fetchall()

    # Construir jerarquía
    jerarquia = defaultdict(lambda: defaultdict(set))

    for row in result:
        marca = row.marca
        categoria = row.categoria
        subcategoria = row.subcategoria

        if marca and categoria:
            if subcategoria:
                jerarquia[marca][categoria].add(subcategoria)
            else:
                if categoria not in jerarquia[marca]:
                    jerarquia[marca][categoria] = set()

    # Convertir a formato serializable
    return {
        marca: {cat: sorted(list(subcats)) if subcats else [] for cat, subcats in cats.items()}
        for marca, cats in sorted(jerarquia.items())
    }


@router.get("/ventas-tienda-nube/overrides")
@_sin_costo()
def get_overrides_tn(
    from_date: str = Query(...),
    to_date: str = Query(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene todos los overrides de ventas TN para un rango de fechas.
    Devuelve un diccionario con it_transaction como clave.
    """
    from app.models.venta_override import VentaTiendaNubeOverride

    # Primero obtener los it_transaction del período
    query = text(f"""
        SELECT DISTINCT it_transaction
        FROM ventas_tienda_nube_metricas
        WHERE fecha_venta >= :from_date AND fecha_venta <= :to_date
            AND {metrica_presente("ventas_tienda_nube_metricas")}
    """)

    result = db.execute(query, {"from_date": from_date, "to_date": to_date}).fetchall()
    it_transactions = [r[0] for r in result]

    if not it_transactions:
        return {}

    # Obtener overrides
    overrides = (
        db.query(VentaTiendaNubeOverride).filter(VentaTiendaNubeOverride.it_transaction.in_(it_transactions)).all()
    )

    return {
        o.it_transaction: {
            "codigo": o.codigo,
            "descripcion": o.descripcion,
            "marca": o.marca,
            "categoria": o.categoria,
            "subcategoria": o.subcategoria,
            "cliente": o.cliente,
            "cantidad": float(o.cantidad) if o.cantidad else None,
            "precio_unitario": float(o.precio_unitario) if o.precio_unitario else None,
            "costo_unitario": float(o.costo_unitario) if o.costo_unitario else None,
        }
        for o in overrides
    }


@router.post("/ventas-tienda-nube/override")
def set_override_tn(
    request: VentaOverrideRequest, db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)
):
    """
    Guarda o actualiza el override de datos para una venta TN.
    Usa UPSERT para manejar concurrencia cuando se hacen múltiples llamadas simultáneas.
    Un costo requiere `ventas.editar_costo` y deja una fila en `auditoria` en la misma transacción; cualquier otro
    campo, `ventas_tn.editar_overrides`.
    """
    from sqlalchemy.dialects.postgresql import insert
    from app.models.venta_override import VentaTiendaNubeOverride

    usuario_id = current_user.id if hasattr(current_user, "id") else None
    _exigir_editar_overrides(db, current_user, request)
    costo_anterior = None
    if request.costo_unitario is not None:
        costo_manual.exigir_permiso(db, current_user)
        # The row lock keeps the old cost the audit records right under concurrent saves of the same sale.
        costo_anterior = (
            db.query(VentaTiendaNubeOverride.costo_unitario)
            .filter(VentaTiendaNubeOverride.it_transaction == request.it_transaction)
            .with_for_update()
            .scalar()
        )

    # Helper para limpiar strings vacíos
    def clean_str(val):
        if val is None or val == "":
            return None
        return val

    # Preparar valores para el upsert
    valores_insert = {
        "it_transaction": request.it_transaction,
        "codigo": clean_str(request.codigo),
        "descripcion": clean_str(request.descripcion),
        "marca": clean_str(request.marca),
        "categoria": clean_str(request.categoria),
        "subcategoria": clean_str(request.subcategoria),
        "cliente": clean_str(request.cliente),
        "cantidad": request.cantidad,
        "precio_unitario": request.precio_unitario,
        "costo_unitario": request.costo_unitario,
        "usuario_id": usuario_id,
    }

    # Preparar valores para update (solo campos que vinieron en el request)
    valores_update = {"usuario_id": usuario_id}

    # Campos de texto
    for campo in ["codigo", "descripcion", "marca", "categoria", "subcategoria", "cliente"]:
        val = getattr(request, campo)
        if val is not None:
            valores_update[campo] = clean_str(val)

    # Campos numéricos
    for campo in ["cantidad", "precio_unitario", "costo_unitario"]:
        val = getattr(request, campo)
        if val is not None:
            valores_update[campo] = val

    # UPSERT: INSERT ... ON CONFLICT DO UPDATE
    stmt = insert(VentaTiendaNubeOverride).values(**valores_insert)
    stmt = stmt.on_conflict_do_update(index_elements=["it_transaction"], set_=valores_update)

    db.execute(stmt)
    if request.costo_unitario is not None:
        _auditar_override_tn(
            db, usuario_id, request.it_transaction, costo_anterior, request.costo_unitario, request.motivo
        )
    db.commit()

    return {"success": True, "it_transaction": request.it_transaction}


@router.delete("/ventas-tienda-nube/override/{it_transaction}")
def delete_override_tn(
    it_transaction: int,
    motivo: Optional[str] = Query(None, max_length=costo_manual.MOTIVO_MAX),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Elimina un override de venta TN. Si tenía un costo manual, requiere `ventas.editar_costo` y deja una fila en
    `auditoria` en la misma transacción; si tenía otros campos, `ventas_tn.editar_overrides`."""
    from app.models.venta_override import VentaTiendaNubeOverride
    from fastapi import HTTPException

    override = (
        db.query(VentaTiendaNubeOverride)
        .filter(VentaTiendaNubeOverride.it_transaction == it_transaction)
        .with_for_update()
        .first()
    )

    if not override:
        raise HTTPException(status_code=404, detail="Override no encontrado")

    _exigir_editar_overrides(db, current_user, override)
    if override.costo_unitario is not None:
        costo_manual.exigir_permiso(db, current_user)
        _auditar_override_tn(db, current_user.id, it_transaction, override.costo_unitario, None, motivo)
    db.delete(override)
    db.commit()

    return {"success": True, "it_transaction": it_transaction}
