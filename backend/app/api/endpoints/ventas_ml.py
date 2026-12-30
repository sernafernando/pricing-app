import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, desc
from typing import List, Optional
from datetime import UTC, datetime, date, timedelta
import httpx
import io
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from app.core.database import get_db, get_async_db
from app.models.venta_ml import VentaML
from app.models.usuario import Usuario
from app.models.marca_pm import MarcaPM
from app.services.ml_orders_ingestion.list_history import PRECIO_ACTUAL_VIGENTE_SQL
from app.services.ml_ventas_metricas_costo import COSTO_SI_JOIN, COSTO_SIN_IVA_SQL, sin_costo
from app.services.pm_scope import is_full_view
from app.api.deps import get_current_user, require_permiso
from pydantic import BaseModel, ConfigDict
from decimal import Decimal
from app.utils.ml_metrics_calculator import calcular_metricas_ml
from app.utils.text import clean_code

logger = logging.getLogger(__name__)


def get_pares_marca_cat_usuario_ventas(db: Session, usuario: Usuario) -> Optional[set]:
    """
    Obtiene los pares (marca, categoría) asignados al usuario si no puede ver todo.
    Retorna None si el usuario puede ver todo. Retorna set vacío si no tiene asignaciones.

    La decisión de "ve todo" se delega en pm_scope.is_full_view, que contempla
    tanto el rol vigente (rol_id) como el permiso ventas_ml.ver_todas_marcas.
    """
    if is_full_view(usuario, db):
        return None

    pares = db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id == usuario.id).all()
    return {(m.upper(), c.upper()) for m, c in pares} if pares else set()


# The old Métricas ML screen's permission (`/dashboard-metricas-ml`): the brand scope (`pm_scope`) bounds WHICH sales
# a viewer reads, never WHETHER they may read them (metricas-vendedor-scope, 09/12).
VER_DASHBOARD = "ventas_ml.ver_dashboard"
# Syncing the sales from ML writes: the sync permission, not the screen's.
SINCRONIZAR = "admin.sincronizar"
# The sales' cost, ganancia and markup: the Rentabilidad permission too, never the screen's alone.
VER_RENTABILIDAD = "ventas_ml.ver_rentabilidad"
_SOLO_PANTALLA = [Depends(require_permiso(VER_DASHBOARD))]
_CON_COSTO = [Depends(require_permiso(VER_DASHBOARD)), Depends(require_permiso(VER_RENTABILIDAD))]

router = APIRouter()


# Schemas
class VentaMLResponse(BaseModel):
    id_venta: int
    id_operacion: int
    item_id: Optional[int]
    fecha: datetime
    marca: Optional[str]
    categoria: Optional[str]
    subcategoria: Optional[str]
    codigo_item: Optional[str]
    descripcion: Optional[str]
    cantidad: int
    monto_unitario: Optional[Decimal]
    monto_total: Decimal
    costo_sin_iva: Optional[Decimal]
    iva: Optional[Decimal]
    cambio_al_momento: Optional[Decimal]
    ml_logistic_type: Optional[str]
    ml_id: Optional[int]
    ml_shipment_cost_seller: Optional[Decimal]

    model_config = ConfigDict(from_attributes=True)


class MetricasDiariasResponse(BaseModel):
    fecha: date
    total_ventas: int
    total_unidades: int
    monto_total_ars: Decimal
    costo_envios_total: Decimal
    ventas_full: int
    ventas_flex: int
    ventas_dropoff: int

    model_config = ConfigDict(from_attributes=True)


class SyncVentasRequest(BaseModel):
    from_date: str  # YYYY-MM-DD
    to_date: str  # YYYY-MM-DD


# Endpoints


@router.post("/ventas-ml/sync", dependencies=[Depends(require_permiso(SINCRONIZAR))])
async def sync_ventas_ml(
    request: SyncVentasRequest, db: Session = Depends(get_async_db), current_user: dict = Depends(get_current_user)
):
    """
    Sincroniza ventas desde el endpoint externo e inserta en la base de datos
    """
    try:
        # Llamar al endpoint externo
        url = "http://localhost:8002/api/gbp-parser"
        params = {"strScriptLabel": "scriptDashboard", "fromDate": request.from_date, "toDate": request.to_date}

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            ventas_data = response.json()

        if not isinstance(ventas_data, list):
            raise HTTPException(status_code=500, detail="Respuesta inválida del endpoint externo")

        # Insertar o actualizar ventas
        ventas_insertadas = 0
        ventas_actualizadas = 0
        ventas_errores = 0

        for venta_json in ventas_data:
            try:
                # Verificar si ya existe
                venta_existente = (
                    db.query(VentaML).filter(VentaML.id_operacion == venta_json.get("ID_de_Operación")).first()
                )

                if venta_existente:
                    ventas_actualizadas += 1
                    continue  # Skip si ya existe

                # Crear nueva venta
                venta = VentaML(
                    id_operacion=venta_json.get("ID_de_Operación"),
                    item_id=venta_json.get("item_id"),
                    fecha=datetime.fromisoformat(venta_json.get("Fecha").replace("Z", "+00:00")),
                    marca=venta_json.get("Marca"),
                    categoria=venta_json.get("Categoría"),
                    subcategoria=venta_json.get("SubCategoría"),
                    subcat_id=venta_json.get("subcat_id"),
                    codigo_item=clean_code(venta_json.get("Código_Item")),
                    descripcion=venta_json.get("Descripción"),
                    cantidad=venta_json.get("Cantidad"),
                    monto_unitario=venta_json.get("Monto_Unitario"),
                    monto_total=venta_json.get("Monto_Total"),
                    moneda_costo=venta_json.get("Moneda_Costo"),
                    costo_sin_iva=venta_json.get("Costo_sin_IVA"),
                    iva=venta_json.get("IVA"),
                    cambio_al_momento=venta_json.get("Cambio_al_Momento"),
                    ml_logistic_type=venta_json.get("ML_logistic_type"),
                    ml_id=venta_json.get("ML_id"),
                    ml_shipping_id=venta_json.get("MLShippingID"),
                    ml_shipment_cost_seller=venta_json.get("MLShippmentCost4Seller"),
                    ml_price_free_shipping=venta_json.get("mlp_price4FreeShipping"),
                    ml_base_cost=venta_json.get("ML_base_cost"),
                    ml_pack_id=venta_json.get("ML_pack_id"),
                    price_list=venta_json.get("priceList"),
                )

                db.add(venta)
                ventas_insertadas += 1

            except Exception as e:
                logger.error("Error procesando venta %s: %s", venta_json.get("ID_de_Operación"), e, exc_info=True)
                ventas_errores += 1
                continue

        db.commit()

        return {
            "success": True,
            "message": "Sincronización completada",
            "ventas_insertadas": ventas_insertadas,
            "ventas_actualizadas": ventas_actualizadas,
            "ventas_errores": ventas_errores,
            "total_procesadas": len(ventas_data),
        }

    except httpx.HTTPError as e:
        raise HTTPException(status_code=500, detail=f"Error al consultar API externa: {str(e)}")
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Error en sincronización: {str(e)}")


@router.get("/ventas-ml", response_model=List[VentaMLResponse], dependencies=_CON_COSTO)
def get_ventas_ml(
    from_date: Optional[str] = Query(None, description="Fecha desde (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, description="Fecha hasta (YYYY-MM-DD)"),
    marca: Optional[str] = Query(None, description="Filtrar por marca"),
    categoria: Optional[str] = Query(None, description="Filtrar por categoría"),
    limit: int = Query(1000, le=5000, description="Límite de resultados"),
    offset: int = Query(0, description="Offset para paginación"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas de MercadoLibre con filtros opcionales
    """
    query = db.query(VentaML)

    # Aplicar filtros
    if from_date:
        fecha_desde = datetime.fromisoformat(from_date)
        query = query.filter(VentaML.fecha >= fecha_desde)

    if to_date:
        fecha_hasta = datetime.fromisoformat(to_date)
        # Agregar un día para incluir todas las ventas del día to_date
        fecha_hasta = fecha_hasta + timedelta(days=1)
        query = query.filter(VentaML.fecha < fecha_hasta)

    if marca:
        query = query.filter(VentaML.marca == marca)

    if categoria:
        query = query.filter(VentaML.categoria == categoria)

    # Ordenar por fecha descendente y aplicar paginación
    ventas = query.order_by(desc(VentaML.fecha)).limit(limit).offset(offset).all()

    return ventas


@router.get("/ventas-ml/stats", dependencies=_SOLO_PANTALLA)
def get_ventas_stats(
    from_date: Optional[str] = Query(None, description="Fecha desde (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, description="Fecha hasta (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene estadísticas agregadas de ventas
    """
    query = db.query(
        func.count(VentaML.id_venta).label("total_ventas"),
        func.sum(VentaML.cantidad).label("total_unidades"),
        func.sum(VentaML.monto_total).label("monto_total"),
        func.sum(VentaML.ml_shipment_cost_seller).label("costo_envios"),
        func.count(func.distinct(VentaML.item_id)).label("productos_unicos"),
    )

    # Aplicar filtros de fecha
    if from_date:
        fecha_desde = datetime.fromisoformat(from_date)
        query = query.filter(VentaML.fecha >= fecha_desde)

    if to_date:
        fecha_hasta = datetime.fromisoformat(to_date)
        fecha_hasta = fecha_hasta + timedelta(days=1)
        query = query.filter(VentaML.fecha < fecha_hasta)

    result = query.first()

    # Estadísticas por tipo de logística
    logistica_query = db.query(VentaML.ml_logistic_type, func.count(VentaML.id_venta).label("cantidad"))

    if from_date:
        logistica_query = logistica_query.filter(VentaML.fecha >= datetime.fromisoformat(from_date))
    if to_date:
        logistica_query = logistica_query.filter(VentaML.fecha < datetime.fromisoformat(to_date) + timedelta(days=1))

    logistica_stats = logistica_query.group_by(VentaML.ml_logistic_type).all()

    return {
        "total_ventas": result.total_ventas or 0,
        "total_unidades": result.total_unidades or 0,
        "monto_total": float(result.monto_total or 0),
        "costo_envios": float(result.costo_envios or 0),
        "productos_unicos": result.productos_unicos or 0,
        "por_logistica": {item.ml_logistic_type: item.cantidad for item in logistica_stats if item.ml_logistic_type},
    }


@router.get("/ventas-ml/top-productos", dependencies=_SOLO_PANTALLA)
def get_top_productos(
    from_date: Optional[str] = Query(None),
    to_date: Optional[str] = Query(None),
    limit: int = Query(10, le=100),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene los productos más vendidos
    """
    query = db.query(
        VentaML.item_id,
        VentaML.descripcion,
        VentaML.marca,
        func.count(VentaML.id_venta).label("total_ventas"),
        func.sum(VentaML.cantidad).label("unidades_vendidas"),
        func.sum(VentaML.monto_total).label("monto_total"),
    ).filter(VentaML.item_id.isnot(None))

    if from_date:
        query = query.filter(VentaML.fecha >= datetime.fromisoformat(from_date))
    if to_date:
        query = query.filter(VentaML.fecha < datetime.fromisoformat(to_date) + timedelta(days=1))

    top_productos = (
        query.group_by(VentaML.item_id, VentaML.descripcion, VentaML.marca)
        .order_by(desc("unidades_vendidas"))
        .limit(limit)
        .all()
    )

    return [
        {
            "item_id": p.item_id,
            "descripcion": p.descripcion,
            "marca": p.marca,
            "total_ventas": p.total_ventas,
            "unidades_vendidas": p.unidades_vendidas,
            "monto_total": float(p.monto_total or 0),
        }
        for p in top_productos
    ]


@router.get("/ventas-ml/por-marca", dependencies=_SOLO_PANTALLA)
def get_ventas_por_marca(
    from_date: Optional[str] = Query(None),
    to_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas agrupadas por marca
    """
    query = db.query(
        VentaML.marca,
        func.count(VentaML.id_venta).label("total_ventas"),
        func.sum(VentaML.cantidad).label("unidades_vendidas"),
        func.sum(VentaML.monto_total).label("monto_total"),
    ).filter(VentaML.marca.isnot(None))

    if from_date:
        query = query.filter(VentaML.fecha >= datetime.fromisoformat(from_date))
    if to_date:
        query = query.filter(VentaML.fecha < datetime.fromisoformat(to_date) + timedelta(days=1))

    por_marca = query.group_by(VentaML.marca).order_by(desc("monto_total")).all()

    return [
        {
            "marca": m.marca,
            "total_ventas": m.total_ventas,
            "unidades_vendidas": m.unidades_vendidas,
            "monto_total": float(m.monto_total or 0),
        }
        for m in por_marca
    ]


class VentaDetalladaResponse(BaseModel):
    codigo_item: Optional[str]
    marca: Optional[str]
    descripcion: Optional[str]
    cantidad: int
    monto_total: Decimal
    costo_sin_iva: Optional[Decimal]
    iva: Optional[Decimal]
    subcat_id: Optional[int]
    proveedor: Optional[str]
    ufc: Optional[datetime]  # Última fecha de compra
    envio: Optional[Decimal]  # Precio para envío gratis
    upv: Optional[Decimal]  # Último precio de venta

    model_config = ConfigDict(from_attributes=True)


@router.get("/ventas-ml/detalladas", response_model=List[VentaDetalladaResponse], dependencies=_CON_COSTO)
def get_ventas_detalladas(
    from_date: Optional[str] = Query(None, description="Fecha desde (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, description="Fecha hasta (YYYY-MM-DD)"),
    item_id: Optional[int] = Query(None, description="ID de item específico"),
    dias: Optional[int] = Query(30, description="Últimos N días (si no se especifica from_date/to_date)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene ventas detalladas por producto con información completa del ERP.
    Replica la query SQL del dashboard de ventas.

    Incluye: cantidad vendida, monto total, costo s/IVA, IVA, proveedor,
    última fecha de compra, precio envío gratis, último precio de venta.
    """

    # Si no se especifican fechas, usar últimos N días
    if not from_date and not to_date:
        fecha_hasta = datetime.now(UTC)
        fecha_desde = fecha_hasta - timedelta(days=dias)
    else:
        fecha_desde = datetime.fromisoformat(from_date) if from_date else datetime.now(UTC) - timedelta(days=30)
        fecha_hasta = datetime.fromisoformat(to_date) if to_date else datetime.now(UTC)

    # Agregar un día a fecha_hasta para incluir todo el día
    fecha_hasta = fecha_hasta + timedelta(days=1)

    # Query principal: agrupar ventas por item_id
    codigo_item = func.trim(VentaML.codigo_item)  # old sales keep the spaces GBP had: same product, one row
    query = db.query(
        VentaML.item_id,
        codigo_item.label("codigo_item"),
        VentaML.marca,
        VentaML.descripcion,
        func.sum(VentaML.cantidad).label("cantidad_total"),
        func.sum(VentaML.monto_total).label("monto_total"),
        VentaML.costo_sin_iva,
        VentaML.iva,
        VentaML.subcat_id,
    ).filter(
        and_(
            VentaML.fecha >= fecha_desde,
            VentaML.fecha < fecha_hasta,
            VentaML.item_id.isnot(None),
            VentaML.item_id != 460,  # Excluir item_id 460 como en la query original
        )
    )

    # Filtro por item_id específico si se proporciona
    if item_id:
        query = query.filter(VentaML.item_id == item_id)

    # Agrupar y ordenar por cantidad vendida descendente
    ventas_agrupadas = (
        query.group_by(
            VentaML.item_id,
            codigo_item,
            VentaML.marca,
            VentaML.descripcion,
            VentaML.costo_sin_iva,
            VentaML.iva,
            VentaML.subcat_id,
        )
        .order_by(desc("cantidad_total"))
        .all()
    )

    # Batch-fetch latest ml_price_free_shipping and monto_unitario per item_id
    # to avoid N+1 queries inside the loop
    item_ids = [v.item_id for v in ventas_agrupadas if v.item_id is not None]

    envio_by_item: dict = {}
    upv_by_item: dict = {}

    if item_ids:
        # Latest ml_price_free_shipping per item using window function
        envio_subq = (
            db.query(
                VentaML.item_id,
                VentaML.ml_price_free_shipping,
                func.row_number().over(partition_by=VentaML.item_id, order_by=desc(VentaML.fecha)).label("rn"),
            )
            .filter(VentaML.item_id.in_(item_ids))
            .subquery()
        )
        envio_rows = (
            db.query(envio_subq.c.item_id, envio_subq.c.ml_price_free_shipping).filter(envio_subq.c.rn == 1).all()
        )
        envio_by_item = {r[0]: r[1] for r in envio_rows}

        # Latest monto_unitario per item using window function
        upv_subq = (
            db.query(
                VentaML.item_id,
                VentaML.monto_unitario,
                func.row_number().over(partition_by=VentaML.item_id, order_by=desc(VentaML.fecha)).label("rn"),
            )
            .filter(VentaML.item_id.in_(item_ids))
            .subquery()
        )
        upv_rows = db.query(upv_subq.c.item_id, upv_subq.c.monto_unitario).filter(upv_subq.c.rn == 1).all()
        upv_by_item = {r[0]: r[1] for r in upv_rows}

    # Construir respuesta con datos adicionales
    resultados = []
    for venta in ventas_agrupadas:
        # Obtener proveedor (última venta con ese item_id)
        # Nota: Esto requeriría acceso a tbSupplier, tbCommercialTransactions, tbItemTransactions
        # que no están en los modelos actuales. Por ahora lo dejamos en None.
        proveedor = None
        ufc = None

        # Lookup from batch-fetched dicts (no per-item queries)
        envio = envio_by_item.get(venta.item_id)
        upv = upv_by_item.get(venta.item_id)

        resultados.append(
            {
                "codigo_item": venta.codigo_item,
                "marca": venta.marca,
                "descripcion": venta.descripcion,
                "cantidad": int(venta.cantidad_total or 0),
                "monto_total": venta.monto_total or Decimal(0),
                "costo_sin_iva": venta.costo_sin_iva,
                "iva": venta.iva,
                "subcat_id": venta.subcat_id,
                "proveedor": proveedor,
                "ufc": ufc,
                "envio": envio,
                "upv": upv,
            }
        )

    return resultados


class OperacionConMetricasResponse(BaseModel):
    # Datos de la operación
    id_operacion: int
    ml_id: Optional[str]
    pack_id: Optional[int]
    fecha_venta: datetime

    # Datos del producto
    item_id: Optional[int]
    codigo: Optional[str]
    descripcion: Optional[str]
    categoria: Optional[str]
    subcategoria: Optional[str]
    marca: Optional[str]

    # Datos de la venta
    cantidad: Decimal
    monto_unitario: Decimal
    monto_total: Decimal
    iva: Decimal
    pricelist_id: Optional[int]
    tipo_publicacion: Optional[str]

    # Costos
    costo_sin_iva: Optional[Decimal]  # None = unknown cost (costo SI interface §7), never 0
    costo_total: Optional[Decimal]

    # Métricas calculadas
    comision_porcentaje: Decimal
    comision_pesos: Decimal
    costo_envio: Decimal
    monto_limpio: Decimal
    markup_porcentaje: Optional[Decimal]
    offset_flex: Decimal = Decimal("0")

    # Estado: True = orden cancelada (se muestra grisada, no computa en métricas)
    is_cancelled: bool = False

    model_config = ConfigDict(from_attributes=True)


# The cost SQL of a list other than 1 (TP-Link list 8, D3): that list's cost on the sale date x that date's rate.
# List 1 is costo SI (`COSTO_SIN_IVA_SQL`, S13).
_COSTO_LISTA_SQL = f"""COALESCE(
                CASE WHEN {PRECIO_ACTUAL_VIGENTE_SQL} THEN
                    CASE WHEN ticl.curr_id = 2 THEN
                        ticl.coslis_price * COALESCE(
                            (SELECT tc.venta FROM tipo_cambio tc WHERE tc.moneda = 'USD' AND tc.fecha <= tmloh.mlo_cd::date ORDER BY tc.fecha DESC LIMIT 1),
                            (SELECT ceh.ceh_exchange FROM tb_cur_exch_history ceh WHERE ceh.ceh_cd <= tmloh.mlo_cd ORDER BY ceh.ceh_cd DESC LIMIT 1)
                        )
                    ELSE
                        ticl.coslis_price
                    END
                END,
                (
                    SELECT CASE
                        WHEN iclh.curr_id = 2 THEN  -- USD
                            CASE
                                WHEN iclh.iclh_price = 0 THEN ticl.coslis_price * COALESCE(
                                    (SELECT tc.venta FROM tipo_cambio tc WHERE tc.moneda = 'USD' AND tc.fecha <= tmloh.mlo_cd::date ORDER BY tc.fecha DESC LIMIT 1),
                                    (SELECT ceh.ceh_exchange FROM tb_cur_exch_history ceh WHERE ceh.ceh_cd <= tmloh.mlo_cd ORDER BY ceh.ceh_cd DESC LIMIT 1)
                                )
                                ELSE iclh.iclh_price * COALESCE(
                                    (SELECT tc.venta FROM tipo_cambio tc WHERE tc.moneda = 'USD' AND tc.fecha <= tmloh.mlo_cd::date ORDER BY tc.fecha DESC LIMIT 1),
                                    (SELECT ceh.ceh_exchange FROM tb_cur_exch_history ceh WHERE ceh.ceh_cd <= tmloh.mlo_cd ORDER BY ceh.ceh_cd DESC LIMIT 1)
                                )
                            END
                        ELSE  -- ARS
                            CASE
                                WHEN iclh.iclh_price = 0 THEN ticl.coslis_price
                                ELSE iclh.iclh_price
                            END
                    END
                    FROM tb_item_cost_list_history iclh
                    LEFT JOIN tb_item_cost_list ticl
                        ON ticl.item_id = iclh.item_id
                        AND ticl.coslis_id = %(coslis_id)s
                    WHERE iclh.item_id = tmlod.item_id
                      AND iclh.iclh_cd <= tmloh.mlo_cd
                      AND iclh.coslis_id = %(coslis_id)s
                    ORDER BY iclh.iclh_id DESC
                    LIMIT 1
                ),
                (
                    SELECT CASE
                        WHEN ticl.curr_id = 2 THEN  -- USD
                            ticl.coslis_price * COALESCE(
                                (SELECT tc.venta FROM tipo_cambio tc WHERE tc.moneda = 'USD' AND tc.fecha <= tmloh.mlo_cd::date ORDER BY tc.fecha DESC LIMIT 1),
                                (SELECT ceh.ceh_exchange FROM tb_cur_exch_history ceh WHERE ceh.ceh_cd <= tmloh.mlo_cd ORDER BY ceh.ceh_cd DESC LIMIT 1)
                            )
                        ELSE  -- ARS
                            ticl.coslis_price
                    END
                    FROM tb_item_cost_list ticl
                    WHERE ticl.item_id = tmlod.item_id
                      AND ticl.coslis_id = %(coslis_id)s
                ),
                0
            )"""


def fetch_operaciones_con_metricas(
    db: Session,
    *,
    from_date: str,
    to_date: str,
    ml_id: Optional[str] = None,
    codigo: Optional[str] = None,
    marcas: Optional[str] = None,
    categorias: Optional[str] = None,
    tiendas_oficiales: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 1000,
    offset: int = 0,
    pares_usuario: Optional[set] = None,
    coslis_id: int = 1,
) -> List[dict]:
    """
    Núcleo compartido que computa las operaciones de ML con todas las métricas
    LIVE desde las tablas crudas del ERP (costo real, comisión real, ml_id real).

    Extraído desde el endpoint `get_operaciones_con_metricas` SIN cambios de
    comportamiento. Dos puntos parametrizados respecto al original:
      1. `coslis_id` reemplaza el `coslis_id = 1` hardcodeado en el SQL (default 1
         preserva el comportamiento histórico de ML). Una futura lista de costos
         independiente para otra marca = pasar otro coslis_id.
      2. `pares_usuario` se recibe como parámetro (antes se calculaba dentro del
         endpoint). El filtro post-loop por par (marca, categoría) es idéntico:
         None = ve todo, set vacío = no ve nada.

    Args:
        db: Sesión SQLAlchemy (se usa su conexión raw psycopg2 para el SQL crudo).
        pares_usuario: None = sin restricción por par marca/categoría; set vacío =
            no ve nada; set con pares = solo esos (marca, categoría) en UPPER.
        coslis_id: id de la lista de costos a usar en los JOIN/subqueries de costo.

    Returns:
        Lista de dicts con todas las métricas calculadas por fila.
    """
    to_date_full = to_date + " 23:59:59"

    query_str = """
    WITH sales_data AS (
        SELECT DISTINCT ON (tmlod.mlo_id)
            tmlod.mlo_id as id_operacion,
            tmlod.item_id,
            tmloh.mlo_cd as fecha_venta,
            COALESCE(tb.brand_desc, pe.marca) as marca,
            COALESCE(tc.cat_desc, pe.categoria) as categoria,
            COALESCE(tsc.subcat_desc, (SELECT s.subcat_desc FROM tb_subcategory s WHERE s.subcat_id = pe.subcategoria_id LIMIT 1)) as subcategoria,
            COALESCE(ti.item_code, pe.codigo) as codigo,
            COALESCE(UPPER(ti.item_desc), UPPER(pe.descripcion)) as descripcion,
            tmlod.mlo_quantity as cantidad,
            tmlod.mlo_unit_price as monto_unitario,
            tmlod.mlo_unit_price * tmlod.mlo_quantity as monto_total,

            -- Costo sin IVA en PESOS (convierte USD a ARS usando tipo de cambio)
            -- TC: Primero tipo_cambio, fallback tb_cur_exch_history
            {costo_sin_iva_sql} as costo_sin_iva,

            -- IVA: SIEMPRE desde productos_erp (sin fallback que cause errores)
            pe.iva as iva,

            tmloh.ml_id,
            tmloh.ml_pack_id as pack_id,

            -- Estado de cancelación (para mostrar grisado; no computa en métricas)
            (tmloh.mlo_status = 'cancelled' OR COALESCE(tmloh.mlo_iscancelled, FALSE)) as is_cancelled,

            -- Costo de envío del producto (viene con IVA)
            pe.envio as envio_producto,

            -- Comisión base porcentaje (comision_base + adicional_cuota según pricelist)
            -- SIEMPRE usar pe.subcategoria_id (productos_erp) para evitar errores cuando tb_item no existe
            -- Usar comisiones versionadas (comisiones_base + comisiones_versiones)
            -- Resolución de pricelist: histórico > sale_order > publicación actual
            COALESCE(
                (
                    SELECT 
                        cb.comision_base + COALESCE(
                            (
                                SELECT cac.adicional
                                FROM comisiones_adicionales_cuota cac
                                WHERE cac.version_id = cv.id
                                  AND cac.cuotas = CASE
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (17, 18) THEN 3
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (14, 19) THEN 6
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (13, 20) THEN 9
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (23, 21) THEN 12
                                      ELSE NULL
                                  END
                                LIMIT 1
                            ),
                            0
                        )
                    FROM subcategorias_grupos sg
                    JOIN comisiones_base cb ON cb.grupo_id = sg.grupo_id
                    JOIN comisiones_versiones cv ON cv.id = cb.version_id
                    WHERE sg.subcat_id = COALESCE(tsc.subcat_id, pe.subcategoria_id)
                      AND tmloh.mlo_cd::date BETWEEN cv.fecha_desde AND COALESCE(cv.fecha_hasta, '9999-12-31'::date)
                    LIMIT 1
                ),
                12.0
            ) as comision_base_porcentaje,

            -- subcat_id: SIEMPRE usar pe.subcategoria_id como fuente principal
            COALESCE(tsc.subcat_id, pe.subcategoria_id) as subcat_id,

            -- Price list: usar histórico de orders, fallback a Sale Order, último fallback a items_publicados
            COALESCE(
                tmloh.prli_id,  -- HISTÓRICO: guardado al momento de la venta
                tsoh.prli_id,   -- FALLBACK 1: Sale Order (puede ser NULL)
                CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END  -- FALLBACK 2: publicación actual
            ) as pricelist_id,

            -- Tipo de logística del envío (self_service = Flex, fulfillment = Full, etc.)
            COALESCE(tmlos.ml_logistic_type, tmlos.mllogistic_type) as ml_logistic_type,

            -- Costo real de envío que pagó el vendedor según ML (con IVA)
            -- 0 cuando el comprador paga, > 0 cuando pagamos nosotros
            COALESCE(tmlos.mlshippmentcost4seller, 0) as seller_shipping_cost,

            -- Monto total del shipment (para prorratear envío proporcional en packs)
            -- Suma monto_unitario*cantidad de todas las orders que comparten el mismo shipping
            COALESCE(
                (SELECT SUM(od2.mlo_unit_price * od2.mlo_quantity)
                 FROM tb_mercadolibre_orders_detail od2
                 JOIN tb_mercadolibre_orders_header oh2 ON oh2.mlo_id = od2.mlo_id
                 WHERE oh2.mlshippingid = tmloh.mlshippingid
                ), tmlod.mlo_unit_price * tmlod.mlo_quantity
            ) as shipment_total

        FROM tb_mercadolibre_orders_detail tmlod

        LEFT JOIN tb_mercadolibre_orders_header tmloh
            ON tmloh.comp_id = tmlod.comp_id
            AND tmloh.mlo_id = tmlod.mlo_id

        LEFT JOIN tb_sale_order_header tsoh
            ON tsoh.comp_id = tmlod.comp_id
            AND tsoh.mlo_id = tmlod.mlo_id
            AND tsoh.soh_borrado_en_gbp_at IS NULL

        LEFT JOIN tb_item ti
            ON ti.comp_id = tmlod.comp_id
            AND ti.item_id = tmlod.item_id

        LEFT JOIN productos_erp pe
            ON pe.item_id = tmlod.item_id

        LEFT JOIN tb_mercadolibre_items_publicados tmlip
            ON tmlip.comp_id = tmlod.comp_id
            AND tmlip.mlp_id = tmlod.mlp_id

        LEFT JOIN tb_mercadolibre_orders_shipping tmlos
            ON tmlos.comp_id = tmlod.comp_id
            AND tmlos.mlo_id = tmlod.mlo_id

        LEFT JOIN tb_commercial_transactions tct
            ON tct.comp_id = tmlod.comp_id
            AND tct.mlo_id = tmlod.mlo_id

        LEFT JOIN tb_category tc
            ON tc.comp_id = tmlod.comp_id
            AND tc.cat_id = ti.cat_id

        LEFT JOIN tb_subcategory tsc
            ON tsc.comp_id = tmlod.comp_id
            AND tsc.cat_id = ti.cat_id
            AND tsc.subcat_id = ti.subcat_id

        LEFT JOIN tb_brand tb
            ON tb.comp_id = tmlod.comp_id
            AND tb.brand_id = ti.brand_id

        LEFT JOIN tb_item_taxes tit
            ON ti.comp_id = tit.comp_id
            AND ti.item_id = tit.item_id

        LEFT JOIN tb_tax_name ttn
            ON ttn.comp_id = ti.comp_id
            AND ttn.tax_id = tit.tax_id

        LEFT JOIN tb_item_cost_list ticl
            ON ticl.comp_id = tmlod.comp_id
            AND ticl.item_id = tmlod.item_id
            AND ticl.coslis_id = %(coslis_id)s{costo_si_join}

        WHERE tmlod.item_id NOT IN (460, 3042)
          AND tmloh.mlo_cd BETWEEN %(from_date)s AND %(to_date)s
          -- Las canceladas NO se excluyen: se devuelven marcadas (is_cancelled) para
          -- mostrarlas grisadas en pantalla. No computan en los KPIs agregados, que
          -- salen de ml_ventas_metricas (filtrado por is_cancelled en dashboard_ml).
          {tienda_oficial_filter}
          {ml_id_filter}
          {codigo_filter}
          {marca_filter}
          {categoria_filter}
          {search_filter}
    )
    SELECT * FROM sales_data
    ORDER BY fecha_venta DESC, id_operacion
    LIMIT %(limit)s OFFSET %(offset)s
    """

    # Construir filtros dinámicos usando placeholders seguros
    tienda_oficial_filter = ""
    store_ids_param = None
    if tiendas_oficiales:
        store_ids = [int(id.strip()) for id in tiendas_oficiales.split(",") if id.strip().isdigit()]
        if store_ids:
            store_ids_param = store_ids
            tienda_oficial_filter = "AND tmlip.mlp_official_store_id = ANY(%(store_ids)s)"

    ml_id_filter = ""
    if ml_id:
        ml_id_filter = "AND tmloh.ml_id = %(ml_id)s"

    codigo_filter = ""
    if codigo:
        codigo_filter = "AND (ti.item_code ILIKE %(codigo)s OR pe.codigo ILIKE %(codigo)s)"

    marca_filter = ""
    marcas_param = None
    if marcas:
        marcas_list = [m.strip() for m in marcas.split(",") if m.strip()]
        if marcas_list:
            marcas_param = marcas_list
            marca_filter = "AND (tb.brand_desc = ANY(%(marcas)s) OR pe.marca = ANY(%(marcas)s))"

    categoria_filter = ""
    categorias_param = None
    if categorias:
        categorias_list = [c.strip() for c in categorias.split(",") if c.strip()]
        if categorias_list:
            categorias_param = categorias_list
            categoria_filter = "AND (tc.cat_desc = ANY(%(categorias)s) OR pe.categoria = ANY(%(categorias)s))"

    search_filter = ""
    if search:
        search_filter = """AND (
            ti.item_code ILIKE %(search_pattern)s 
            OR pe.codigo ILIKE %(search_pattern)s
            OR ti.item_desc ILIKE %(search_pattern)s
            OR pe.descripcion ILIKE %(search_pattern)s
        )"""

    # List 1 = costo SI (S13); any other list (TP-Link list 8, D3) keeps its list-cost SQL.
    es_costo_si = coslis_id == 1
    query_str = query_str.format(
        costo_sin_iva_sql=COSTO_SIN_IVA_SQL if es_costo_si else _COSTO_LISTA_SQL,
        costo_si_join=f"\n\n        {COSTO_SI_JOIN}" if es_costo_si else "",
        tienda_oficial_filter=tienda_oficial_filter,
        ml_id_filter=ml_id_filter,
        codigo_filter=codigo_filter,
        marca_filter=marca_filter,
        categoria_filter=categoria_filter,
        search_filter=search_filter,
    )

    # Preparar parámetros
    params = {
        "from_date": from_date,
        "to_date": to_date_full,
        "limit": limit,
        "offset": offset,
        "coslis_id": coslis_id,
    }

    if ml_id:
        params["ml_id"] = ml_id
    if codigo:
        params["codigo"] = f"%{codigo}%"
    if search:
        params["search_pattern"] = f"%{search}%"
    if store_ids_param:
        params["store_ids"] = store_ids_param
    if marcas_param:
        params["marcas"] = marcas_param
    if categorias_param:
        params["categorias"] = categorias_param

    # Ejecutar via raw connection (psycopg2) que soporta %(param)s nativo
    # Obtener la conexión raw de psycopg2
    raw_connection = db.connection().connection
    cursor = raw_connection.cursor()
    cursor.execute(query_str, params)

    # Convertir resultado a formato compatible
    columns = [desc[0] for desc in cursor.description]
    from collections import namedtuple

    Row = namedtuple("Row", columns)
    rows = [Row(*row) for row in cursor.fetchall()]
    cursor.close()

    # Procesar cada fila y calcular métricas
    operaciones = []
    for row in rows:
        # Filtrar por marcas del PM si no es admin/gerente
        # (Los demás filtros ya se aplicaron en el SQL)
        if pares_usuario is not None:
            if len(pares_usuario) == 0:
                continue  # Sin pares asignados, no ve nada
            marca_upper = (row.marca or "").upper()
            cat_upper = (row.categoria or "").upper()
            if (marca_upper, cat_upper) not in pares_usuario:
                continue

        # Usar el costo de envío del PRODUCTO (productos_erp.envio)
        # Ya viene con IVA, el helper lo multiplica por cantidad y le resta el IVA
        costo_envio_producto = None
        if row.envio_producto:
            costo_envio_producto = float(row.envio_producto)

        # Calcular métricas usando el helper
        metricas = calcular_metricas_ml(
            monto_unitario=float(row.monto_unitario or 0),
            cantidad=float(row.cantidad or 1),
            iva_porcentaje=float(row.iva or 0),
            costo_unitario_sin_iva=float(row.costo_sin_iva or 0),
            costo_envio_ml=costo_envio_producto,
            count_per_pack=1,
            subcat_id=row.subcat_id if hasattr(row, "subcat_id") else None,
            pricelist_id=row.pricelist_id,
            fecha_venta=row.fecha_venta,
            comision_base_porcentaje=float(row.comision_base_porcentaje or 12.0),
            db_session=db,
            ml_logistic_type=row.ml_logistic_type if hasattr(row, "ml_logistic_type") else None,
            seller_shipping_cost=float(row.seller_shipping_cost)
            if hasattr(row, "seller_shipping_cost") and row.seller_shipping_cost
            else None,
            shipment_total=float(row.shipment_total) if hasattr(row, "shipment_total") and row.shipment_total else None,
        )

        # Mapeo de pricelist_id a nombre
        pricelist_names = {
            4: "Clásica",
            12: "Clásica",
            17: "3 Cuotas",
            18: "3 Cuotas",
            14: "6 Cuotas",
            19: "6 Cuotas",
            13: "9 Cuotas",
            20: "9 Cuotas",
            23: "12 Cuotas",
            21: "12 Cuotas",
        }
        tipo_publicacion = (
            pricelist_names.get(row.pricelist_id, f"Lista {row.pricelist_id}") if row.pricelist_id else None
        )

        # Costo total
        conocido = row.costo_sin_iva is not None  # unknown cost stays unknown (costo SI interface §7)
        if not conocido:
            sin_costo(row.item_id, row.fecha_venta)
        costo_total = float(row.costo_sin_iva) * float(row.cantidad or 1) if conocido else None

        operaciones.append(
            {
                "id_operacion": row.id_operacion,
                "ml_id": row.ml_id,
                "pack_id": row.pack_id,
                "fecha_venta": row.fecha_venta,
                "item_id": row.item_id,
                "codigo": row.codigo,
                "descripcion": row.descripcion,
                "categoria": row.categoria,
                "subcategoria": row.subcategoria,
                "marca": row.marca,
                "cantidad": Decimal(str(row.cantidad or 0)),
                "monto_unitario": Decimal(str(row.monto_unitario or 0)),
                "monto_total": Decimal(str(row.monto_total or 0)),
                "iva": Decimal(str(row.iva or 0)),
                "pricelist_id": row.pricelist_id,
                "tipo_publicacion": tipo_publicacion,
                "costo_sin_iva": Decimal(str(row.costo_sin_iva)) if conocido else None,
                "costo_total": Decimal(str(costo_total)) if conocido else None,
                "comision_porcentaje": Decimal(str(row.comision_base_porcentaje or 0)),
                "comision_pesos": Decimal(str(metricas["comision_ml"])),
                "costo_envio": Decimal(str(metricas["costo_envio"])),
                "monto_limpio": Decimal(str(metricas["monto_limpio"])),
                "markup_porcentaje": Decimal(str(metricas["markup_porcentaje"])) if conocido else None,
                "offset_flex": Decimal(str(metricas["offset_flex"])),
                # Ganancia ya calculada por el helper (monto_limpio - costo_total_sin_iva)
                "ganancia": Decimal(str(metricas["ganancia"])) if conocido else None,
                # Tipo de logística crudo del ERP (self_service, fulfillment, etc.)
                # Aditivo: el response model de ML lo ignora; lo usa el detalle TP-Link.
                "ml_logistic_type": row.ml_logistic_type if hasattr(row, "ml_logistic_type") else None,
                "is_cancelled": bool(row.is_cancelled),
            }
        )

    return operaciones


@router.get(
    "/ventas-ml/operaciones-con-metricas",
    response_model=List[OperacionConMetricasResponse],
    dependencies=_CON_COSTO,
)
def get_operaciones_con_metricas(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    ml_id: Optional[str] = Query(None, description="Filtrar por ML ID"),
    codigo: Optional[str] = Query(None, description="Filtrar por código de producto"),
    marcas: Optional[str] = Query(None, description="Filtrar por marcas (separadas por coma)"),
    categorias: Optional[str] = Query(None, description="Filtrar por categorías (separadas por coma)"),
    tiendas_oficiales: Optional[str] = Query(
        None, description="Filtrar por tiendas oficiales (IDs separados por coma)"
    ),
    pm_ids: Optional[str] = Query(None, description="IDs de PMs separados por coma (solo admin)"),
    search: Optional[str] = Query(None, description="Buscar en código o descripción"),
    limit: int = Query(1000, le=50000, description="Límite de resultados"),
    offset: int = Query(0, description="Offset para paginación"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """
    Obtiene operaciones de ML con todas las métricas calculadas (comisión, markup, etc.)
    Si el usuario no es admin/gerente, solo ve sus marcas asignadas.
    Soporta paginación server-side con limit/offset.

    Wrapper delgado: calcula `pares_usuario` como siempre y delega en
    `fetch_operaciones_con_metricas` con `coslis_id=1` (comportamiento histórico).
    """

    # Obtener pares marca+categoría del usuario para filtrar
    # Si pm_ids está presente (usuario admin seleccionó PMs), usar esos en lugar del usuario actual
    if pm_ids:
        pm_ids_list = [int(id.strip()) for id in pm_ids.split(",") if id.strip().isdigit()]
        if pm_ids_list:
            pares_pms = (
                db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pm_ids_list)).distinct().all()
            )
            pares_usuario = {(m.upper(), c.upper()) for m, c in pares_pms} if pares_pms else set()
        else:
            pares_usuario = get_pares_marca_cat_usuario_ventas(db, current_user)
    else:
        pares_usuario = get_pares_marca_cat_usuario_ventas(db, current_user)

    return fetch_operaciones_con_metricas(
        db,
        from_date=from_date,
        to_date=to_date,
        ml_id=ml_id,
        codigo=codigo,
        marcas=marcas,
        categorias=categorias,
        tiendas_oficiales=tiendas_oficiales,
        search=search,
        limit=limit,
        offset=offset,
        pares_usuario=pares_usuario,
        coslis_id=1,
    )


@router.get("/ventas-ml/exportar-operaciones", dependencies=_CON_COSTO)
def exportar_operaciones(
    from_date: str = Query(..., description="Fecha desde (YYYY-MM-DD)"),
    to_date: str = Query(..., description="Fecha hasta (YYYY-MM-DD)"),
    marcas: Optional[str] = Query(None),
    categorias: Optional[str] = Query(None),
    tiendas_oficiales: Optional[str] = Query(None),
    pm_ids: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """
    Exporta TODAS las operaciones filtradas a Excel (sin límite de paginación).
    """
    # Copiar lógica de get_operaciones_con_metricas pero sin límite
    if pm_ids:
        pm_ids_list = [int(id.strip()) for id in pm_ids.split(",") if id.strip().isdigit()]
        if pm_ids_list:
            pares_pms = (
                db.query(MarcaPM.marca, MarcaPM.categoria).filter(MarcaPM.usuario_id.in_(pm_ids_list)).distinct().all()
            )
            pares_usuario = {(m.upper(), c.upper()) for m, c in pares_pms} if pares_pms else set()
        else:
            pares_usuario = get_pares_marca_cat_usuario_ventas(db, current_user)
    else:
        pares_usuario = get_pares_marca_cat_usuario_ventas(db, current_user)

    to_date_full = to_date + " 23:59:59"

    # Reutilizar el query SQL (copiado desde get_operaciones_con_metricas)
    query_str = """
    WITH sales_data AS (
        SELECT DISTINCT ON (tmlod.mlo_id)
            tmlod.mlo_id as id_operacion,
            tmlod.item_id,
            tmloh.mlo_cd as fecha_venta,
            COALESCE(tb.brand_desc, pe.marca) as marca,
            COALESCE(tc.cat_desc, pe.categoria) as categoria,
            COALESCE(tsc.subcat_desc, (SELECT s.subcat_desc FROM tb_subcategory s WHERE s.subcat_id = pe.subcategoria_id LIMIT 1)) as subcategoria,
            COALESCE(ti.item_code, pe.codigo) as codigo,
            COALESCE(UPPER(ti.item_desc), UPPER(pe.descripcion)) as descripcion,
            tmlod.mlo_quantity as cantidad,
            tmlod.mlo_unit_price as monto_unitario,
            tmlod.mlo_unit_price * tmlod.mlo_quantity as monto_total,
            {costo_sin_iva_sql} as costo_sin_iva,
            pe.iva as iva,
            tmloh.ml_id,
            tmloh.ml_pack_id as pack_id,
            pe.envio as envio_producto,
            COALESCE(
                (
                    SELECT 
                        cb.comision_base + COALESCE(
                            (
                                SELECT cac.adicional
                                FROM comisiones_adicionales_cuota cac
                                WHERE cac.version_id = cv.id
                                  AND cac.cuotas = CASE
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (17, 18) THEN 3
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (14, 19) THEN 6
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (13, 20) THEN 9
                                      WHEN COALESCE(tmloh.prli_id, tsoh.prli_id, CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END) IN (23, 21) THEN 12
                                      ELSE NULL
                                  END
                                LIMIT 1
                            ),
                            0
                        )
                    FROM subcategorias_grupos sg
                    JOIN comisiones_base cb ON cb.grupo_id = sg.grupo_id
                    JOIN comisiones_versiones cv ON cv.id = cb.version_id
                    WHERE sg.subcat_id = COALESCE(tsc.subcat_id, pe.subcategoria_id)
                      AND tmloh.mlo_cd::date BETWEEN cv.fecha_desde AND COALESCE(cv.fecha_hasta, '9999-12-31'::date)
                    LIMIT 1
                ),
                12.0
            ) as comision_base_porcentaje,
            COALESCE(tsc.subcat_id, pe.subcategoria_id) as subcat_id,
            COALESCE(
                tmloh.prli_id,
                tsoh.prli_id,
                CASE WHEN tmloh.mlo_ismshops = TRUE THEN tmlip.prli_id4mercadoshop ELSE tmlip.prli_id END
            ) as pricelist_id,

            -- Tipo de logística del envío (self_service = Flex, fulfillment = Full, etc.)
            COALESCE(tmlos.ml_logistic_type, tmlos.mllogistic_type) as ml_logistic_type,

            -- Costo real de envío que pagó el vendedor según ML (con IVA)
            -- 0 cuando el comprador paga, > 0 cuando pagamos nosotros
            COALESCE(tmlos.mlshippmentcost4seller, 0) as seller_shipping_cost,

            -- Monto total del shipment (para prorratear envío proporcional en packs)
            COALESCE(
                (SELECT SUM(od2.mlo_unit_price * od2.mlo_quantity)
                 FROM tb_mercadolibre_orders_detail od2
                 JOIN tb_mercadolibre_orders_header oh2 ON oh2.mlo_id = od2.mlo_id
                 WHERE oh2.mlshippingid = tmloh.mlshippingid
                ), tmlod.mlo_unit_price * tmlod.mlo_quantity
            ) as shipment_total

        FROM tb_mercadolibre_orders_detail tmlod
        LEFT JOIN tb_mercadolibre_orders_header tmloh
            ON tmloh.comp_id = tmlod.comp_id AND tmloh.mlo_id = tmlod.mlo_id
        LEFT JOIN tb_sale_order_header tsoh
            ON tsoh.comp_id = tmlod.comp_id AND tsoh.mlo_id = tmlod.mlo_id AND tsoh.soh_borrado_en_gbp_at IS NULL
        LEFT JOIN tb_item ti
            ON ti.comp_id = tmlod.comp_id AND ti.item_id = tmlod.item_id
        LEFT JOIN productos_erp pe
            ON pe.item_id = tmlod.item_id
        LEFT JOIN tb_mercadolibre_items_publicados tmlip
            ON tmlip.comp_id = tmlod.comp_id AND tmlip.mlp_id = tmlod.mlp_id
        LEFT JOIN tb_mercadolibre_orders_shipping tmlos
            ON tmlos.comp_id = tmlod.comp_id AND tmlos.mlo_id = tmlod.mlo_id
        LEFT JOIN tb_commercial_transactions tct
            ON tct.comp_id = tmlod.comp_id AND tct.mlo_id = tmlod.mlo_id
        LEFT JOIN tb_category tc
            ON tc.comp_id = tmlod.comp_id AND tc.cat_id = ti.cat_id
        LEFT JOIN tb_subcategory tsc
            ON tsc.comp_id = tmlod.comp_id AND tsc.cat_id = ti.cat_id AND tsc.subcat_id = ti.subcat_id
        LEFT JOIN tb_brand tb
            ON tb.comp_id = tmlod.comp_id AND tb.brand_id = ti.brand_id
        LEFT JOIN tb_item_taxes tit
            ON ti.comp_id = tit.comp_id AND ti.item_id = tit.item_id
        LEFT JOIN tb_tax_name ttn
            ON ttn.comp_id = ti.comp_id AND ttn.tax_id = tit.tax_id
        LEFT JOIN tb_item_cost_list ticl
            ON ticl.comp_id = tmlod.comp_id AND ticl.item_id = tmlod.item_id AND ticl.coslis_id = 1{costo_si_join}

        WHERE tmlod.item_id NOT IN (460, 3042)
          AND tmloh.mlo_cd BETWEEN %(from_date)s AND %(to_date)s
          AND tmloh.mlo_status <> 'cancelled'
          {tienda_oficial_filter}
          {marca_filter}
          {categoria_filter}
    )
    SELECT * FROM sales_data
    ORDER BY fecha_venta DESC, id_operacion
    """

    # Construir filtros dinámicos usando placeholders seguros
    tienda_oficial_filter = ""
    store_ids_param = None
    if tiendas_oficiales:
        store_ids = [int(id.strip()) for id in tiendas_oficiales.split(",") if id.strip().isdigit()]
        if store_ids:
            store_ids_param = store_ids
            tienda_oficial_filter = "AND tmlip.mlp_official_store_id = ANY(%(store_ids)s)"

    marca_filter = ""
    marcas_param = None
    if marcas:
        marcas_list = [m.strip() for m in marcas.split(",") if m.strip()]
        if marcas_list:
            marcas_param = marcas_list
            marca_filter = "AND (tb.brand_desc = ANY(%(marcas)s) OR pe.marca = ANY(%(marcas)s))"

    categoria_filter = ""
    categorias_param = None
    if categorias:
        categorias_list = [c.strip() for c in categorias.split(",") if c.strip()]
        if categorias_list:
            categorias_param = categorias_list
            categoria_filter = "AND (tc.cat_desc = ANY(%(categorias)s) OR pe.categoria = ANY(%(categorias)s))"

    query_str = query_str.format(
        costo_sin_iva_sql=COSTO_SIN_IVA_SQL,
        costo_si_join=f"\n        {COSTO_SI_JOIN}",
        tienda_oficial_filter=tienda_oficial_filter,
        marca_filter=marca_filter,
        categoria_filter=categoria_filter,
    )

    params = {"from_date": from_date, "to_date": to_date_full}

    # Agregar parámetros de filtros solo si existen
    if store_ids_param:
        params["store_ids"] = store_ids_param
    if marcas_param:
        params["marcas"] = marcas_param
    if categorias_param:
        params["categorias"] = categorias_param

    # Ejecutar query
    raw_connection = db.connection().connection
    cursor = raw_connection.cursor()
    cursor.execute(query_str, params)

    columns = [desc[0] for desc in cursor.description]
    from collections import namedtuple

    Row = namedtuple("Row", columns)
    rows = [Row(*row) for row in cursor.fetchall()]
    cursor.close()

    # Procesar operaciones
    operaciones = []
    for row in rows:
        if pares_usuario is not None:
            if len(pares_usuario) == 0:
                continue
            marca_upper = (row.marca or "").upper()
            cat_upper = (row.categoria or "").upper()
            if (marca_upper, cat_upper) not in pares_usuario:
                continue

        costo_envio_producto = None
        if row.envio_producto:
            costo_envio_producto = float(row.envio_producto)

        metricas = calcular_metricas_ml(
            monto_unitario=float(row.monto_unitario or 0),
            cantidad=float(row.cantidad or 1),
            iva_porcentaje=float(row.iva or 0),
            costo_unitario_sin_iva=float(row.costo_sin_iva or 0),
            costo_envio_ml=costo_envio_producto,
            count_per_pack=1,
            subcat_id=row.subcat_id if hasattr(row, "subcat_id") else None,
            pricelist_id=row.pricelist_id,
            fecha_venta=row.fecha_venta,
            comision_base_porcentaje=float(row.comision_base_porcentaje or 12.0),
            db_session=db,
            ml_logistic_type=row.ml_logistic_type if hasattr(row, "ml_logistic_type") else None,
            seller_shipping_cost=float(row.seller_shipping_cost)
            if hasattr(row, "seller_shipping_cost") and row.seller_shipping_cost
            else None,
            shipment_total=float(row.shipment_total) if hasattr(row, "shipment_total") and row.shipment_total else None,
        )

        pricelist_names = {
            4: "Clásica",
            12: "Clásica",
            17: "3 Cuotas",
            18: "3 Cuotas",
            14: "6 Cuotas",
            19: "6 Cuotas",
            13: "9 Cuotas",
            20: "9 Cuotas",
            23: "12 Cuotas",
            21: "12 Cuotas",
        }
        tipo_publicacion = (
            pricelist_names.get(row.pricelist_id, f"Lista {row.pricelist_id}") if row.pricelist_id else None
        )

        conocido = row.costo_sin_iva is not None  # unknown cost stays unknown (costo SI interface §7)
        if not conocido:
            sin_costo(row.item_id, row.fecha_venta)
        costo_total = float(row.costo_sin_iva) * float(row.cantidad or 1) if conocido else None

        operaciones.append(
            {
                "id_operacion": row.id_operacion,
                "fecha": row.fecha_venta,
                "marca": row.marca,
                "categoria": row.categoria,
                "subcategoria": row.subcategoria,
                "codigo_item": row.codigo,
                "descripcion": row.descripcion,
                "cantidad": row.cantidad,
                "monto_unitario": row.monto_unitario,
                "monto_total": row.monto_total,
                "pricelist_id": row.pricelist_id,
                "tipo_publicacion": tipo_publicacion,
                "costo_sin_iva": row.costo_sin_iva,
                "costo_total": costo_total,
                "comision_porcentaje": row.comision_base_porcentaje,
                "comision_pesos": metricas["comision_ml"],
                "costo_envio": metricas["costo_envio"],
                "monto_limpio": metricas["monto_limpio"],
                "markup_porcentaje": metricas["markup_porcentaje"] if conocido else None,
                "offset_flex": metricas["offset_flex"],
            }
        )

    # Crear Excel
    wb = Workbook()
    ws = wb.active
    ws.title = "Operaciones ML"

    # Estilos
    header_fill = PatternFill(start_color="4F81BD", end_color="4F81BD", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    header_alignment = Alignment(horizontal="center", vertical="center")

    # Headers
    headers = [
        "ID Operación",
        "Fecha",
        "Marca",
        "Categoría",
        "Subcategoría",
        "Código",
        "Descripción",
        "Cant",
        "Monto Unit",
        "Monto Total",
        "Pricelist",
        "Tipo Pub",
        "Costo s/IVA",
        "Costo Total",
        "Comisión %",
        "Comisión $",
        "Costo Envío",
        "Monto Limpio",
        "Offset Flex",
        "Markup %",
    ]

    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment

    # Data
    for row_num, op in enumerate(operaciones, 2):
        ws.cell(row=row_num, column=1, value=op["id_operacion"])
        ws.cell(row=row_num, column=2, value=op["fecha"].strftime("%Y-%m-%d %H:%M:%S") if op["fecha"] else "")
        ws.cell(row=row_num, column=3, value=op["marca"])
        ws.cell(row=row_num, column=4, value=op["categoria"])
        ws.cell(row=row_num, column=5, value=op["subcategoria"])
        ws.cell(row=row_num, column=6, value=op["codigo_item"])
        ws.cell(row=row_num, column=7, value=op["descripcion"])
        ws.cell(row=row_num, column=8, value=op["cantidad"])
        ws.cell(row=row_num, column=9, value=float(op["monto_unitario"]) if op["monto_unitario"] else 0)
        ws.cell(row=row_num, column=10, value=float(op["monto_total"]) if op["monto_total"] else 0)
        ws.cell(row=row_num, column=11, value=op["pricelist_id"])
        ws.cell(row=row_num, column=12, value=op["tipo_publicacion"])
        # An unknown cost leaves its cells empty, never 0 (costo SI interface §7)
        ws.cell(row=row_num, column=13, value=float(op["costo_sin_iva"]) if op["costo_sin_iva"] is not None else None)
        ws.cell(row=row_num, column=14, value=float(op["costo_total"]) if op["costo_total"] is not None else None)
        ws.cell(row=row_num, column=15, value=float(op["comision_porcentaje"]))
        ws.cell(row=row_num, column=16, value=float(op["comision_pesos"]))
        ws.cell(row=row_num, column=17, value=float(op["costo_envio"]))
        ws.cell(row=row_num, column=18, value=float(op["monto_limpio"]))
        ws.cell(row=row_num, column=19, value=float(op["offset_flex"]))
        ws.cell(
            row=row_num,
            column=20,
            value=float(op["markup_porcentaje"]) if op["markup_porcentaje"] is not None else None,
        )

    # Ajustar anchos de columna
    column_widths = [12, 20, 15, 20, 20, 15, 40, 8, 12, 12, 10, 12, 12, 12, 10, 12, 12, 12, 12, 10]
    for i, width in enumerate(column_widths, 1):
        ws.column_dimensions[chr(64 + i)].width = width

    # Guardar en memoria
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"operaciones_ml_{from_date}_{to_date}.xlsx"

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
