"""
Endpoint para gestión de pedidos en preparación.
Lee datos de la tabla cache pedido_preparacion_cache que se actualiza cada 5 min
desde la query 67 del ERP via gbp-parser.
"""

from fastapi import APIRouter, Depends, Query, BackgroundTasks
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from datetime import UTC, datetime
from pydantic import BaseModel, ConfigDict
import pytz

from app.core.database import get_db, get_async_db
from app.models.pedido_preparacion_cache import PedidoPreparacionCache
from app.models.tb_item_association import TbItemAssociation
from app.models.producto import ProductoERP
from app.models.produccion_banlist import ProduccionBanlist, ProduccionPrearmado
from app.api.deps import get_current_user, require_algun_permiso
from app.api.endpoints._permisos_preparacion import PERMISOS_PREPARACION_LECTURA, PERMISOS_PREPARACION_SYNC

router = APIRouter()

# Timezone de Argentina
ARGENTINA_TZ = pytz.timezone("America/Argentina/Buenos_Aires")


def convert_to_argentina_tz(utc_dt):
    """Convierte un datetime UTC a timezone de Argentina"""
    if not utc_dt:
        return None
    if utc_dt.tzinfo is None:
        # Si no tiene timezone, asumimos que es UTC
        utc_dt = pytz.utc.localize(utc_dt)
    return utc_dt.astimezone(ARGENTINA_TZ)


# Schemas
class ResumenProductoResponse(BaseModel):
    """Resumen de producto en preparación"""

    id: int
    item_id: Optional[int]
    item_code: Optional[str]
    item_desc: Optional[str]
    cantidad: float
    ml_logistic_type: Optional[str]
    prepara_paquete: int
    updated_at: Optional[datetime]
    esta_prearmado: bool = False  # Flag si está marcado como pre-armado
    cantidad_prearmada: int = 0  # Cantidad de unidades pre-armando

    model_config = ConfigDict(from_attributes=True)


class EstadisticasResponse(BaseModel):
    """Estadísticas de pedidos en preparación"""

    total_items: int
    total_unidades: float
    total_paquetes: int
    por_tipo_envio: List[dict]
    ultima_actualizacion: Optional[datetime]


class SyncResponse(BaseModel):
    """Respuesta de sincronización"""

    status: str
    message: str
    count: int
    timestamp: str


class ComponenteProductoResponse(BaseModel):
    """Componente de un producto de producción"""

    item_id: int
    item_code: str
    item_desc: str
    cantidad: float

    model_config = ConfigDict(from_attributes=True)


# Patrones para vista Producción (hardcodeados)
PRODUCCION_PATRONES = ["Notebook%", "NB%", "NB %", "PC ARMADA%", "AIO%", "AIO %"]


@router.get(
    "/pedidos-preparacion/resumen",
    dependencies=[Depends(require_algun_permiso(PERMISOS_PREPARACION_LECTURA))],
    response_model=List[ResumenProductoResponse],
)
def obtener_resumen(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    logistic_type: Optional[str] = Query(None, description="Filtrar por tipo de envío"),
    search: Optional[str] = Query(None, description="Buscar por código o descripción"),
    vista_produccion: bool = Query(False, description="Filtrar vista Producción (EAN con guión + Notebooks/PC/AIO)"),
    limit: int = Query(500, ge=1, le=2000),
    offset: int = Query(0, ge=0),
):
    """
    Obtiene el resumen de pedidos en preparación desde la tabla cache.
    """
    query = db.query(PedidoPreparacionCache)

    # Filtro vista Producción: EAN con "-" Y (Notebook OR NB OR PC ARMADA OR AIO)
    if vista_produccion:
        from sqlalchemy import or_

        query = query.filter(
            PedidoPreparacionCache.item_code.like("%-%"),
            or_(*[PedidoPreparacionCache.item_desc.ilike(p) for p in PRODUCCION_PATRONES]),
        )

        # Excluir items del banlist de producción
        banlist_items = db.query(ProduccionBanlist.item_id).all()
        if banlist_items:
            banlist_item_ids = [b.item_id for b in banlist_items]
            query = query.filter(~PedidoPreparacionCache.item_id.in_(banlist_item_ids))

    # Filtro por tipo de envío
    if logistic_type:
        query = query.filter(PedidoPreparacionCache.ml_logistic_type == logistic_type)

    # Búsqueda
    if search:
        search_filter = f"%{search}%"
        query = query.filter(
            (PedidoPreparacionCache.item_code.ilike(search_filter))
            | (PedidoPreparacionCache.item_desc.ilike(search_filter))
        )

    # Ordenar por cantidad descendente
    query = query.order_by(PedidoPreparacionCache.cantidad.desc())

    results = query.offset(offset).limit(limit).all()

    # Obtener lista de items pre-armados con cantidades
    prearmados = db.query(ProduccionPrearmado).all()
    prearmados_dict = {p.item_id: p.cantidad for p in prearmados}

    return [
        ResumenProductoResponse(
            id=r.id,
            item_id=r.item_id,
            item_code=r.item_code,
            item_desc=r.item_desc,
            cantidad=float(r.cantidad) if r.cantidad else 0,
            ml_logistic_type=r.ml_logistic_type,
            prepara_paquete=r.prepara_paquete or 0,
            updated_at=convert_to_argentina_tz(r.updated_at),
            esta_prearmado=r.item_id in prearmados_dict if r.item_id else False,
            cantidad_prearmada=prearmados_dict.get(r.item_id, 0) if r.item_id else 0,
        )
        for r in results
    ]


@router.get(
    "/pedidos-preparacion/estadisticas",
    dependencies=[Depends(require_algun_permiso(PERMISOS_PREPARACION_LECTURA))],
    response_model=EstadisticasResponse,
)
def obtener_estadisticas(db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    """
    Obtiene estadísticas de pedidos en preparación.
    """
    # Total de items distintos
    total_items = db.query(func.count(PedidoPreparacionCache.id)).scalar() or 0

    # Total de unidades
    total_unidades = db.query(func.sum(PedidoPreparacionCache.cantidad)).scalar() or 0

    # Total de paquetes
    total_paquetes = db.query(func.sum(PedidoPreparacionCache.prepara_paquete)).scalar() or 0

    # Por tipo de envío
    por_tipo = (
        db.query(
            PedidoPreparacionCache.ml_logistic_type.label("tipo"),
            func.count(PedidoPreparacionCache.id).label("items"),
            func.sum(PedidoPreparacionCache.cantidad).label("unidades"),
            func.sum(PedidoPreparacionCache.prepara_paquete).label("paquetes"),
        )
        .group_by(PedidoPreparacionCache.ml_logistic_type)
        .all()
    )

    # Última actualización (convertir a timezone Argentina)
    ultima_actualizacion = db.query(func.max(PedidoPreparacionCache.updated_at)).scalar()
    ultima_actualizacion = convert_to_argentina_tz(ultima_actualizacion)

    return EstadisticasResponse(
        total_items=total_items,
        total_unidades=float(total_unidades) if total_unidades else 0,
        total_paquetes=int(total_paquetes) if total_paquetes else 0,
        por_tipo_envio=[
            {
                "tipo": t.tipo or "N/A",
                "items": t.items,
                "unidades": float(t.unidades) if t.unidades else 0,
                "paquetes": int(t.paquetes) if t.paquetes else 0,
            }
            for t in por_tipo
        ],
        ultima_actualizacion=ultima_actualizacion,
    )


@router.get(
    "/pedidos-preparacion/tipos-envio", dependencies=[Depends(require_algun_permiso(PERMISOS_PREPARACION_LECTURA))]
)
def obtener_tipos_envio(db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    """
    Obtiene los tipos de envío disponibles.
    """
    tipos = db.query(PedidoPreparacionCache.ml_logistic_type).distinct().all()

    return [t.ml_logistic_type for t in tipos if t.ml_logistic_type]


@router.post(
    "/pedidos-preparacion/sync",
    dependencies=[Depends(require_algun_permiso(PERMISOS_PREPARACION_SYNC))],
    response_model=SyncResponse,
)
async def sincronizar_pedidos(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_async_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Fuerza una sincronización manual de pedidos en preparación.
    """
    from app.scripts.sync_pedidos_preparacion import sync_pedidos_preparacion

    try:
        # Ejecutar sincronización
        result = await sync_pedidos_preparacion(db)

        return SyncResponse(
            status=result.get("status", "unknown"),
            message=result.get("message", "Sincronización completada"),
            count=result.get("count", 0),
            timestamp=result.get("timestamp", datetime.now(UTC).isoformat()),
        )
    except Exception as e:
        return SyncResponse(status="error", message=str(e), count=0, timestamp=datetime.now(UTC).isoformat())


@router.get(
    "/pedidos-preparacion/componentes/{item_id}",
    dependencies=[Depends(require_algun_permiso(PERMISOS_PREPARACION_LECTURA))],
    response_model=List[ComponenteProductoResponse],
)
def obtener_componentes(item_id: int, db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    """
    Obtiene los componentes de un producto de producción desde tb_item_association.

    Retorna los items asociados (item_id_1) con sus cantidades.
    """
    # Obtener asociaciones
    asociaciones = db.query(TbItemAssociation).filter(TbItemAssociation.item_id == item_id).all()

    if not asociaciones:
        return []

    # Obtener detalles de los items asociados.
    # Si el componente no está en productos_erp (común en items "fantasma" del ERP
    # como reemplazos -1), igual lo devolvemos con placeholder para que el front
    # pueda mostrarlo destacado.
    componentes = []
    for asoc in asociaciones:
        producto = db.query(ProductoERP).filter(ProductoERP.item_id == asoc.item_id_1).first()

        componentes.append(
            ComponenteProductoResponse(
                item_id=asoc.item_id_1,
                item_code=producto.codigo if producto and producto.codigo else f"#{asoc.item_id_1}",
                item_desc=producto.descripcion if producto and producto.descripcion else "(componente sin sincronizar)",
                cantidad=float(asoc.iasso_qty) if asoc.iasso_qty else 0.0,
            )
        )

    return componentes
