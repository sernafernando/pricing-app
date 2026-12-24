"""
Endpoint para obtener pedidos DIRECTAMENTE desde la DB local.
Replica la lógica del Export 87 del ERP (WHERE ssos_id = 20)
SIN necesidad de llamar al gbp-parser.
"""

from fastapi import APIRouter, Body, Depends, Query, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import and_, case, or_, func, tuple_
from pydantic import BaseModel, ConfigDict
from typing import Dict, List, Optional
from datetime import UTC, datetime, timedelta
import json

from app.core.database import get_db, get_async_db
from app.api.deps import get_current_user, require_permiso
from app.api.endpoints.pedidos_export_simple import PERMISO_PEDIDOS_PENDIENTES
from app.models.usuario import Usuario
from app.models.sale_order_header import SaleOrderHeader, presente_en_gbp
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_times import SaleOrderTimes
from app.models.tb_customer import TBCustomer
from app.models.tb_item import TBItem
from app.models.tb_user import TBUser
from app.models.tienda_nube_order import TiendaNubeOrder
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.transporte import Transporte
from app.api.endpoints.pedidos_export_simple import PedidoDetallado, ItemPedidoDetalle
from app.scripts._single_run import TurnBudget, collect_failures, error_text
from app.services.sale_orders.superseded import lines_exceed_total
from app.services.tienda_nube_order_client import TiendaNubeOrderClient

import logging

router = APIRouter()
logger = logging.getLogger(__name__)

# What the sync button waits, in all, for the turns of other syncs; its screen gives up at 120 s.
BUTTON_TURN_WAIT_SECONDS = 25.0

# Constantes del ERP
SSOT_STATUS_CLOSED = 40  # Estado "cerrado" en tb_sale_order_times
EXCLUDED_ITEM_IDS = [2953, 2954]  # Items internos excluidos de conteo


@router.get(
    "/pedidos-local",
    response_model=List[PedidoDetallado],
    dependencies=[Depends(require_permiso(PERMISO_PEDIDOS_PENDIENTES))],
)
async def obtener_pedidos_local(
    db: Session = Depends(get_async_db),
    current_user: Usuario = Depends(get_current_user),
    ssos_id: Optional[int] = Query(
        None, description="Filtrar por estado ERP (20=Pendiente, 30=En Proceso, 40=Completado, etc)"
    ),
    solo_tn: bool = Query(False),
    solo_ml: bool = Query(False),
    solo_sin_direccion: bool = Query(False),
    user_id: Optional[int] = Query(None),
    provincia: Optional[str] = Query(None),
    buscar: Optional[str] = Query(None),
    dias_atras: int = Query(60, ge=1, le=365, description="Mostrar solo pedidos de los últimos N días (default: 60)"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """
    Obtiene pedidos DIRECTAMENTE desde la DB local.

    Replica la query del Export 87 del ERP:
    ```sql
    SELECT ... FROM tbSaleOrderHeader tsoh
    LEFT JOIN tbSaleOrderDetail tsod ON ...
    LEFT JOIN tbItem ti ON ...
    LEFT JOIN tbCustomer tc ON ...
    LEFT JOIN tbTiendaNube_Orders ttno ON ...
    WHERE tsoh.ssos_id = ? (opcional)
    ```

    Ventajas:
    - NO depende del gbp-parser (puerto 8002)
    - Más rápido (query directa a DB)
    - Datos siempre actualizados (no necesita sincronización)

    Parámetros:
    - ssos_id: (Opcional) Filtrar por estado en ERP
      - 20 = Pendiente de preparación
      - 30 = En proceso
      - 40 = Completado
      - etc.
    - Resto de filtros: igual que /pedidos-simple
    """
    # Subquery para TiendaNubeOrder: tomar solo 1 registro por (soh_id, bra_id)
    # Esto previene que múltiples registros TN para el mismo pedido
    # multipliquen filas en el resultado del OUTER JOIN.
    # Usamos DISTINCT ON (PostgreSQL) para quedarnos con el más reciente.
    tn_sub = (
        db.query(
            TiendaNubeOrder.soh_id.label("tn_soh_id"),
            TiendaNubeOrder.bra_id.label("tn_bra_id"),
            TiendaNubeOrder.tno_orderid.label("tn_orderid"),
            TiendaNubeOrder.tno_json.label("tn_json"),
        )
        .distinct(TiendaNubeOrder.soh_id, TiendaNubeOrder.bra_id)
        .order_by(TiendaNubeOrder.soh_id, TiendaNubeOrder.bra_id, TiendaNubeOrder.tno_id.desc())
        .subquery("tn_unique")
    )

    # Query base
    query = (
        db.query(
            SaleOrderHeader,
            TBCustomer.cust_name.label("nombre_cliente"),
            TBCustomer.cust_address.label("cust_address"),
            TBCustomer.cust_city.label("cust_city"),
            TBCustomer.cust_zip.label("cust_zip"),
            TBCustomer.cust_phone1.label("cust_phone"),
            TBUser.user_name.label("user_name"),
            tn_sub.c.tn_orderid.label("tn_orderid"),
            tn_sub.c.tn_json.label("tn_json"),
        )
        .outerjoin(
            TBCustomer,
            and_(SaleOrderHeader.cust_id == TBCustomer.cust_id, SaleOrderHeader.comp_id == TBCustomer.comp_id),
        )
        .outerjoin(TBUser, SaleOrderHeader.user_id == TBUser.user_id)
        .outerjoin(
            tn_sub,
            and_(SaleOrderHeader.soh_id == tn_sub.c.tn_soh_id, SaleOrderHeader.bra_id == tn_sub.c.tn_bra_id),
        )
    )

    # FILTRO POR FECHA: Solo pedidos de los últimos N días (desde las 00:00:00 del día inicial)
    fecha_limite = datetime.combine(datetime.now(UTC).date() - timedelta(days=dias_atras), datetime.min.time())
    query = query.filter(SaleOrderHeader.soh_cd >= fecha_limite, presente_en_gbp())

    # Filtro por estado ERP (opcional)
    if ssos_id is not None:
        query = query.filter(SaleOrderHeader.ssos_id == ssos_id)
        # Cuando se filtra por estado activo, excluir pedidos cerrados en tb_sale_order_times
        # (ssot_id=40 indica cerrado). Filtra por comp_id + bra_id + soh_id para evitar
        # colisiones entre sucursales/empresas con el mismo soh_id.
        subquery_cerrados = db.query(SaleOrderTimes.soh_id).filter(
            SaleOrderTimes.ssot_id == SSOT_STATUS_CLOSED,
            SaleOrderTimes.comp_id == SaleOrderHeader.comp_id,
            SaleOrderTimes.bra_id == SaleOrderHeader.bra_id,
            SaleOrderTimes.soh_id == SaleOrderHeader.soh_id,
        )
        query = query.filter(~subquery_cerrados.exists())

    # Filtros adicionales
    if solo_tn:
        # Filtrar por pedidos que tengan registro en tb_tiendanube_orders
        query = query.filter(tn_sub.c.tn_orderid.isnot(None))

    if solo_ml:
        query = query.filter(and_(SaleOrderHeader.soh_mlid.isnot(None), SaleOrderHeader.soh_mlid != ""))

    if user_id:
        query = query.filter(SaleOrderHeader.user_id == user_id)

    if solo_sin_direccion:
        query = query.filter(
            and_(
                or_(
                    SaleOrderHeader.override_shipping_address.is_(None), SaleOrderHeader.override_shipping_address == ""
                ),
                or_(
                    SaleOrderHeader.tiendanube_shipping_address.is_(None),
                    SaleOrderHeader.tiendanube_shipping_address == "",
                ),
                or_(SaleOrderHeader.soh_deliveryaddress.is_(None), SaleOrderHeader.soh_deliveryaddress == ""),
            )
        )

    if provincia:
        query = query.filter(
            or_(
                SaleOrderHeader.override_shipping_province.ilike(f"%{provincia}%"),
                SaleOrderHeader.tiendanube_shipping_province.ilike(f"%{provincia}%"),
            )
        )

    if buscar:
        search_pattern = f"%{buscar}%"

        # Construir lista de filtros
        search_filters = [
            SaleOrderHeader.ws_internalid.ilike(search_pattern),
            SaleOrderHeader.tiendanube_number.ilike(search_pattern),
            SaleOrderHeader.soh_mlid.ilike(search_pattern),
            TBCustomer.cust_name.ilike(search_pattern),
            SaleOrderHeader.override_shipping_address.ilike(search_pattern),
            SaleOrderHeader.tiendanube_shipping_address.ilike(search_pattern),
            SaleOrderHeader.soh_deliveryaddress.ilike(search_pattern),
            SaleOrderHeader.override_shipping_province.ilike(search_pattern),
            SaleOrderHeader.tiendanube_shipping_province.ilike(search_pattern),
            SaleOrderHeader.override_shipping_city.ilike(search_pattern),
            SaleOrderHeader.tiendanube_shipping_city.ilike(search_pattern),
            SaleOrderHeader.override_shipping_recipient.ilike(search_pattern),
            SaleOrderHeader.tiendanube_recipient_name.ilike(search_pattern),
            SaleOrderHeader.soh_observation1.ilike(search_pattern),
            SaleOrderHeader.soh_internalannotation.ilike(search_pattern),
        ]

        # Si es un número, buscar por soh_id
        if buscar.strip().isdigit():
            search_filters.append(SaleOrderHeader.soh_id == int(buscar.strip()))

        query = query.filter(or_(*search_filters))

    # Ordenar por fecha de creación descendente
    query = query.order_by(SaleOrderHeader.soh_cd.desc())

    # Paginación
    query = query.offset(offset).limit(limit)

    # Ejecutar query
    resultados = query.all()

    # Construir respuesta — deduplicar por (comp_id, bra_id, soh_id) como safety net
    # En caso de que JOINs produzcan filas duplicadas por datos inconsistentes
    pedidos = []
    seen_pedidos: set[tuple[int, int, int]] = set()

    # Checks over every live line of the page's orders, in one query (shipping/service items included: soh_total
    # includes them):
    # - en_edicion: GBP marks the lines of an order being edited (sod_isEditing);
    # - lineas_superan_total: Σ qty·price above the order total (which includes IVA) means stale lines.
    claves = list({(p.comp_id, p.bra_id, p.soh_id) for p, *_ in resultados})
    chequeos: dict[tuple[int, int, int], tuple] = {}
    if claves:
        for comp_id, bra_id, soh_id, lineas_total, editando in (
            db.query(
                SaleOrderDetail.comp_id,
                SaleOrderDetail.bra_id,
                SaleOrderDetail.soh_id,
                func.sum(SaleOrderDetail.sod_qty * SaleOrderDetail.sod_price),
                func.max(case((SaleOrderDetail.sod_isediting.is_(True), 1), else_=0)),
            )
            .filter(
                tuple_(SaleOrderDetail.comp_id, SaleOrderDetail.bra_id, SaleOrderDetail.soh_id).in_(claves),
                SaleOrderDetail.sod_superseded_at.is_(None),
            )
            .group_by(SaleOrderDetail.comp_id, SaleOrderDetail.bra_id, SaleOrderDetail.soh_id)
            .all()
        ):
            chequeos[(comp_id, bra_id, soh_id)] = (lineas_total, editando)

    for (
        pedido,
        nombre_cliente,
        cust_address,
        cust_city,
        cust_zip,
        cust_phone,
        user_name,
        tn_orderid,
        tn_json,
    ) in resultados:
        pedido_key = (pedido.comp_id, pedido.bra_id, pedido.soh_id)
        if pedido_key in seen_pedidos:
            logger.warning(
                f"Pedido duplicado ignorado: comp_id={pedido.comp_id}, bra_id={pedido.bra_id}, soh_id={pedido.soh_id}"
            )
            continue
        seen_pedidos.add(pedido_key)

        # Obtener items del pedido agrupados por item_id (excluyendo 2953 y 2954)
        # El ERP puede tener múltiples líneas de detalle para el mismo item_id,
        # así que agrupamos y sumamos cantidades para evitar "duplicados" visuales.
        # Filtrar también por comp_id para evitar bleed entre compañías.
        items_query = (
            db.query(
                SaleOrderDetail.item_id,
                func.sum(SaleOrderDetail.sod_qty).label("total_qty"),
                TBItem.item_desc,
                TBItem.item_code,
            )
            .outerjoin(
                TBItem, and_(SaleOrderDetail.item_id == TBItem.item_id, SaleOrderDetail.comp_id == TBItem.comp_id)
            )
            .filter(
                and_(
                    SaleOrderDetail.comp_id == pedido.comp_id,
                    SaleOrderDetail.soh_id == pedido.soh_id,
                    SaleOrderDetail.bra_id == pedido.bra_id,
                    SaleOrderDetail.sod_superseded_at.is_(None),  # lines GBP replaced on re-save
                    or_(
                        func.coalesce(SaleOrderDetail.item_id, SaleOrderDetail.sod_item_id_origin).is_(None),
                        func.coalesce(SaleOrderDetail.item_id, SaleOrderDetail.sod_item_id_origin).notin_(
                            EXCLUDED_ITEM_IDS
                        ),
                    ),
                )
            )
            .group_by(SaleOrderDetail.item_id, TBItem.item_desc, TBItem.item_code)
        )

        items = []
        total_items = 0
        for item_id, cantidad, item_desc, item_code in items_query.all():
            items.append(
                ItemPedidoDetalle(item_id=item_id, cantidad=cantidad, item_desc=item_desc, item_code=item_code)
            )
            total_items += int(cantidad) if cantidad else 0

        # Excluir pedidos sin items (después de filtrar 2953/2954)
        if total_items == 0:
            continue

        lineas_total, editando = chequeos.get(pedido_key, (None, 0))

        # Parsear datos de TiendaNube desde JSON si existe
        tn_data = {}
        tn_json_has_shipping = False

        if tn_json:
            try:
                tn_parsed = json.loads(tn_json)
                shipping_addr = tn_parsed.get("shipping_address", {})

                # Verificar si el JSON tiene datos de shipping
                if shipping_addr and shipping_addr.get("address"):
                    tn_json_has_shipping = True

                    # Construir dirección completa concatenando campos
                    address_parts = [shipping_addr.get("address", "")]
                    if shipping_addr.get("number"):
                        address_parts.append(shipping_addr.get("number"))
                    if shipping_addr.get("floor"):
                        address_parts.append(shipping_addr.get("floor"))

                    # Agregar localidad si es diferente de city
                    locality = shipping_addr.get("locality", "")
                    city = shipping_addr.get("city", "")
                    if locality and locality != city:
                        address_parts.append(locality)

                    full_address = " ".join(filter(None, address_parts))

                    tn_data = {
                        "ws_internalid": str(tn_orderid) if tn_orderid else pedido.ws_internalid,
                        "tiendanube_number": str(tn_parsed.get("number", ""))
                        if tn_parsed.get("number")
                        else pedido.tiendanube_number,
                        "tiendanube_shipping_address": full_address,
                        "tiendanube_shipping_city": city,
                        "tiendanube_shipping_province": shipping_addr.get("province", ""),
                        "tiendanube_shipping_zipcode": shipping_addr.get("zipcode", ""),
                        "tiendanube_shipping_phone": shipping_addr.get("phone", ""),
                        "tiendanube_recipient_name": shipping_addr.get("name", ""),
                    }
            except (json.JSONDecodeError, KeyError, AttributeError) as e:
                logger.warning(f"Error parsing TN JSON for soh_id {pedido.soh_id}: {e}")

        # Si no hay datos de shipping en el JSON, intentar fallback a API de TN
        if not tn_json_has_shipping and tn_orderid:
            logger.info(f"JSON vacío para pedido {pedido.soh_id}, intentando fallback a API TN para order {tn_orderid}")
            try:
                tn_client = TiendaNubeOrderClient()
                tn_api_data = await tn_client.get_order_details(tn_orderid)

                if tn_api_data:
                    shipping_addr = tn_api_data.get("shipping_address", {})
                    if shipping_addr and shipping_addr.get("address"):
                        logger.info(f"✅ Datos obtenidos desde API TN para order {tn_orderid}")

                        # Construir dirección completa concatenando campos
                        address_parts = [shipping_addr.get("address", "")]
                        if shipping_addr.get("number"):
                            address_parts.append(shipping_addr.get("number"))
                        if shipping_addr.get("floor"):
                            address_parts.append(shipping_addr.get("floor"))

                        locality = shipping_addr.get("locality", "")
                        city = shipping_addr.get("city", "")
                        if locality and locality != city:
                            address_parts.append(locality)

                        full_address = " ".join(filter(None, address_parts))

                        tn_data = {
                            "ws_internalid": str(tn_orderid),
                            "tiendanube_number": str(tn_api_data.get("number", "")),
                            "tiendanube_shipping_address": full_address,
                            "tiendanube_shipping_city": city,
                            "tiendanube_shipping_province": shipping_addr.get("province", ""),
                            "tiendanube_shipping_zipcode": shipping_addr.get("zipcode", ""),
                            "tiendanube_shipping_phone": shipping_addr.get("phone", ""),
                            "tiendanube_recipient_name": shipping_addr.get("name", ""),
                        }
                    else:
                        logger.warning(f"API TN devolvió datos pero sin shipping address para order {tn_orderid}")
            except Exception as e:
                logger.error(f"Error en fallback a API TN para order {tn_orderid}: {e}")

        # Si aún no hay datos, usar fallback a tb_sale_order_header
        if not tn_data:
            tn_data = {
                "ws_internalid": str(tn_orderid) if tn_orderid else pedido.ws_internalid,
                "tiendanube_number": pedido.tiendanube_number,
                "tiendanube_shipping_address": pedido.tiendanube_shipping_address,
                "tiendanube_shipping_city": pedido.tiendanube_shipping_city,
                "tiendanube_shipping_province": pedido.tiendanube_shipping_province,
                "tiendanube_shipping_zipcode": pedido.tiendanube_shipping_zipcode,
                "tiendanube_shipping_phone": pedido.tiendanube_shipping_phone,
                "tiendanube_recipient_name": pedido.tiendanube_recipient_name,
            }

        # Construir pedido detallado
        pedido_dict = {
            # IDs
            "soh_id": pedido.soh_id,
            "comp_id": pedido.comp_id,
            "bra_id": pedido.bra_id,
            "cust_id": pedido.cust_id,
            "user_id": pedido.user_id,
            # Cliente
            "nombre_cliente": nombre_cliente,
            # Usuario (canal)
            "user_name": user_name,
            # Fechas
            "soh_cd": pedido.soh_cd,
            "soh_deliverydate": pedido.soh_deliverydate,
            # Direcciones
            "soh_deliveryaddress": pedido.soh_deliveryaddress,
            "soh_observation2": pedido.soh_observation2,
            # Observaciones
            "soh_observation1": pedido.soh_observation1,
            "soh_internalannotation": pedido.soh_internalannotation,
            # TiendaNube (usar datos parseados del JSON)
            "ws_internalid": tn_data.get("ws_internalid"),
            "tiendanube_number": tn_data.get("tiendanube_number"),
            "tiendanube_shipping_phone": tn_data.get("tiendanube_shipping_phone"),
            "tiendanube_shipping_address": tn_data.get("tiendanube_shipping_address"),
            "tiendanube_shipping_city": tn_data.get("tiendanube_shipping_city"),
            "tiendanube_shipping_province": tn_data.get("tiendanube_shipping_province"),
            "tiendanube_shipping_zipcode": tn_data.get("tiendanube_shipping_zipcode"),
            "tiendanube_recipient_name": tn_data.get("tiendanube_recipient_name"),
            # MercadoLibre
            "soh_mlid": pedido.soh_mlid,
            "mlshippingid": pedido.mlshippingid,
            # Override
            "override_shipping_address": pedido.override_shipping_address,
            "override_shipping_city": pedido.override_shipping_city,
            "override_shipping_province": pedido.override_shipping_province,
            "override_shipping_zipcode": pedido.override_shipping_zipcode,
            "override_shipping_phone": pedido.override_shipping_phone,
            "override_shipping_recipient": pedido.override_shipping_recipient,
            "override_notes": pedido.override_notes,
            "override_modified_at": pedido.override_modified_at,
            "override_num_bultos": pedido.override_num_bultos,
            "override_tipo_domicilio": pedido.override_tipo_domicilio,
            # Dirección de facturación (fallback desde tb_customer)
            "cust_address": cust_address,
            "cust_city": cust_city,
            "cust_zip": cust_zip,
            "cust_phone": cust_phone,
            # Otros
            "soh_packagesqty": pedido.soh_packagesqty,
            "soh_total": pedido.soh_total,
            # Items
            "total_items": total_items,
            "items": items,
            # Checks
            "en_edicion": bool(editando),
            "lineas_superan_total": lines_exceed_total(lineas_total, pedido.soh_total),
        }

        pedidos.append(PedidoDetallado(**pedido_dict))

    return pedidos


@router.get("/pedidos-local/usuarios-disponibles", dependencies=[Depends(require_permiso(PERMISO_PEDIDOS_PENDIENTES))])
def obtener_usuarios_disponibles_local(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    ssos_id: Optional[int] = Query(None),
    dias_atras: int = Query(60, ge=1, le=365),
):
    """
    Usuarios (canales/vendedores) que tienen pedidos en la DB local.
    Usa la misma base de filtros que /pedidos-local.
    """
    fecha_limite = datetime.combine(datetime.now(UTC).date() - timedelta(days=dias_atras), datetime.min.time())

    query = db.query(SaleOrderHeader.user_id, TBUser.user_name).outerjoin(
        TBUser, SaleOrderHeader.user_id == TBUser.user_id
    )

    # Filtros base (misma lógica que /pedidos-local)
    query = query.filter(
        SaleOrderHeader.soh_cd >= fecha_limite,
        presente_en_gbp(),
        SaleOrderHeader.user_id.isnot(None),
    )
    if ssos_id is not None:
        query = query.filter(SaleOrderHeader.ssos_id == ssos_id)
        subquery_cerrados = db.query(SaleOrderTimes.soh_id).filter(
            SaleOrderTimes.ssot_id == SSOT_STATUS_CLOSED,
            SaleOrderTimes.comp_id == SaleOrderHeader.comp_id,
            SaleOrderTimes.bra_id == SaleOrderHeader.bra_id,
            SaleOrderTimes.soh_id == SaleOrderHeader.soh_id,
        )
        query = query.filter(~subquery_cerrados.exists())

    usuarios = query.distinct().order_by(TBUser.user_name.asc().nullslast()).all()

    return [{"user_id": u.user_id, "user_name": u.user_name or f"User {u.user_id}"} for u in usuarios]


@router.get(
    "/pedidos-local/provincias-disponibles", dependencies=[Depends(require_permiso(PERMISO_PEDIDOS_PENDIENTES))]
)
def obtener_provincias_disponibles_local(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    ssos_id: Optional[int] = Query(None),
    dias_atras: int = Query(60, ge=1, le=365),
):
    """
    Provincias únicas en pedidos de la DB local.
    Prioriza override > TN.
    """
    fecha_limite = datetime.combine(datetime.now(UTC).date() - timedelta(days=dias_atras), datetime.min.time())

    provincia_efectiva = func.coalesce(
        SaleOrderHeader.override_shipping_province, SaleOrderHeader.tiendanube_shipping_province
    ).label("provincia")

    query = db.query(provincia_efectiva).filter(
        SaleOrderHeader.soh_cd >= fecha_limite,
        presente_en_gbp(),
        provincia_efectiva.isnot(None),
        provincia_efectiva != "",
    )
    if ssos_id is not None:
        query = query.filter(SaleOrderHeader.ssos_id == ssos_id)
        subquery_cerrados = db.query(SaleOrderTimes.soh_id).filter(
            SaleOrderTimes.ssot_id == SSOT_STATUS_CLOSED,
            SaleOrderTimes.comp_id == SaleOrderHeader.comp_id,
            SaleOrderTimes.bra_id == SaleOrderHeader.bra_id,
            SaleOrderTimes.soh_id == SaleOrderHeader.soh_id,
        )
        query = query.filter(~subquery_cerrados.exists())

    provincias = query.distinct().order_by(provincia_efectiva.asc()).all()

    return [p.provincia for p in provincias if p.provincia]


# ── Schemas para envíos flex asociados a pedidos ──────────────────────


class EnvioFlexInfo(BaseModel):
    """Info resumida de un envío flex asociado a un pedido."""

    shipping_id: str
    fecha_envio: Optional[str] = None
    estado: Optional[str] = None  # manual_status: ready_to_ship, shipped, delivered
    logistica_nombre: Optional[str] = None
    logistica_color: Optional[str] = None
    transporte_nombre: Optional[str] = None
    transporte_color: Optional[str] = None
    pistoleado_at: Optional[datetime] = None
    pistoleado_caja: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


@router.post("/pedidos-local/envios-flex", dependencies=[Depends(require_permiso(PERMISO_PEDIDOS_PENDIENTES))])
def obtener_envios_flex_por_pedidos(
    soh_ids: List[int] = Body(..., embed=True),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> Dict[int, List[EnvioFlexInfo]]:
    """
    Dado una lista de soh_ids, devuelve un mapa {soh_id: [envios_flex]}
    con la info resumida de cada envío flex asociado.

    Un pedido puede tener 0 o más envíos flex (por ejemplo, reenvíos).
    """
    if not soh_ids:
        return {}

    # Limitar a 500 IDs por request
    if len(soh_ids) > 500:
        soh_ids = soh_ids[:500]

    # Query batch: traer etiquetas manuales que tengan manual_soh_id en la lista
    results = (
        db.query(
            EtiquetaEnvio.manual_soh_id,
            EtiquetaEnvio.shipping_id,
            EtiquetaEnvio.fecha_envio,
            EtiquetaEnvio.manual_status,
            EtiquetaEnvio.pistoleado_at,
            EtiquetaEnvio.pistoleado_caja,
            EtiquetaEnvio.created_at,
            Logistica.nombre.label("logistica_nombre"),
            Logistica.color.label("logistica_color"),
            Transporte.nombre.label("transporte_nombre"),
            Transporte.color.label("transporte_color"),
        )
        .outerjoin(Logistica, EtiquetaEnvio.logistica_id == Logistica.id)
        .outerjoin(Transporte, EtiquetaEnvio.transporte_id == Transporte.id)
        .filter(
            EtiquetaEnvio.manual_soh_id.in_(soh_ids),
            EtiquetaEnvio.es_manual.is_(True),
        )
        .order_by(EtiquetaEnvio.created_at.desc())
        .all()
    )

    # Agrupar por soh_id
    envios_map: Dict[int, List[EnvioFlexInfo]] = {}
    for row in results:
        soh_id = row.manual_soh_id
        if soh_id not in envios_map:
            envios_map[soh_id] = []
        envios_map[soh_id].append(
            EnvioFlexInfo(
                shipping_id=row.shipping_id,
                fecha_envio=str(row.fecha_envio) if row.fecha_envio else None,
                estado=row.manual_status,
                logistica_nombre=row.logistica_nombre,
                logistica_color=row.logistica_color,
                transporte_nombre=row.transporte_nombre,
                transporte_color=row.transporte_color,
                pistoleado_at=row.pistoleado_at,
                pistoleado_caja=row.pistoleado_caja,
                created_at=row.created_at,
            )
        )

    return envios_map


@router.get("/pedidos-local/estadisticas", dependencies=[Depends(require_permiso(PERMISO_PEDIDOS_PENDIENTES))])
def obtener_estadisticas_local(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    ssos_id: Optional[int] = Query(None, description="Filtrar estadísticas por estado ERP (20=Pendiente)"),
    dias_atras: int = Query(60, ge=1, le=365, description="Mostrar solo pedidos de los últimos N días (default: 60)"),
):
    """
    Estadísticas de pedidos en la DB local.
    Si se proporciona ssos_id, filtra por ese estado (ej: 20 para pendientes).
    EXCLUYE pedidos cerrados (ssot_id = 40 en tb_sale_order_times).
    EXCLUYE pedidos con más de dias_atras días de antigüedad.
    """
    # Subquery correlada para excluir pedidos cerrados (respeta comp_id + bra_id)
    subquery_cerrados = db.query(SaleOrderTimes.soh_id).filter(
        SaleOrderTimes.ssot_id == SSOT_STATUS_CLOSED,
        SaleOrderTimes.comp_id == SaleOrderHeader.comp_id,
        SaleOrderTimes.bra_id == SaleOrderHeader.bra_id,
        SaleOrderTimes.soh_id == SaleOrderHeader.soh_id,
    )

    # Filtro de fecha: Solo pedidos de los últimos N días (desde las 00:00:00 del día inicial)
    fecha_limite = datetime.combine(datetime.now(UTC).date() - timedelta(days=dias_atras), datetime.min.time())

    # Base query
    base_filter = [~subquery_cerrados.exists(), SaleOrderHeader.soh_cd >= fecha_limite, presente_en_gbp()]
    if ssos_id is not None:
        base_filter.append(SaleOrderHeader.ssos_id == ssos_id)

    # Total de pedidos
    query = db.query(func.count(SaleOrderHeader.soh_id))
    if base_filter:
        query = query.filter(and_(*base_filter))
    total_pedidos = query.scalar()

    # Total de items
    query = (
        db.query(func.sum(SaleOrderDetail.sod_qty))
        .join(
            SaleOrderHeader,
            and_(SaleOrderDetail.soh_id == SaleOrderHeader.soh_id, SaleOrderDetail.bra_id == SaleOrderHeader.bra_id),
        )
        .filter(
            SaleOrderDetail.sod_superseded_at.is_(None),
            or_(
                func.coalesce(SaleOrderDetail.item_id, SaleOrderDetail.sod_item_id_origin).is_(None),
                func.coalesce(SaleOrderDetail.item_id, SaleOrderDetail.sod_item_id_origin).notin_(EXCLUDED_ITEM_IDS),
            ),
        )
    )
    if base_filter:
        query = query.filter(and_(*base_filter))
    total_items = query.scalar() or 0

    # Con TiendaNube (contar pedidos que tienen registro en tb_tiendanube_orders)
    query = (
        db.query(func.count(SaleOrderHeader.soh_id))
        .join(
            TiendaNubeOrder,
            and_(SaleOrderHeader.soh_id == TiendaNubeOrder.soh_id, SaleOrderHeader.bra_id == TiendaNubeOrder.bra_id),
        )
        .filter(TiendaNubeOrder.tno_orderid.isnot(None))
    )
    if base_filter:
        query = query.filter(and_(*base_filter))
    con_tiendanube = query.scalar()

    # Con MercadoLibre
    query = db.query(func.count(SaleOrderHeader.soh_id)).filter(
        and_(SaleOrderHeader.soh_mlid.isnot(None), SaleOrderHeader.soh_mlid != "")
    )
    if base_filter:
        query = query.filter(and_(*base_filter))
    con_mercadolibre = query.scalar()

    # Sin dirección
    query = db.query(func.count(SaleOrderHeader.soh_id)).filter(
        and_(
            or_(SaleOrderHeader.override_shipping_address.is_(None), SaleOrderHeader.override_shipping_address == ""),
            or_(
                SaleOrderHeader.tiendanube_shipping_address.is_(None), SaleOrderHeader.tiendanube_shipping_address == ""
            ),
            or_(SaleOrderHeader.soh_deliveryaddress.is_(None), SaleOrderHeader.soh_deliveryaddress == ""),
        )
    )
    if base_filter:
        query = query.filter(and_(*base_filter))
    sin_direccion = query.scalar()

    return {
        "total_pedidos": total_pedidos,
        "total_items": int(total_items),
        "con_tiendanube": con_tiendanube,
        "con_mercadolibre": con_mercadolibre,
        "sin_direccion": sin_direccion,
        "ultima_sync": None,  # No aplica en modo local
        "dias_filtro": dias_atras,
        "fecha_desde": fecha_limite.strftime("%Y-%m-%d"),
    }


@router.post("/pedidos-local/sincronizar", dependencies=[Depends(require_permiso(PERMISO_PEDIDOS_PENDIENTES))])
async def sincronizar_pedidos_local(
    db: Session = Depends(get_async_db), current_user: Usuario = Depends(get_current_user)
):
    """
    Sincroniza las tablas de pedidos desde el ERP (últimos 7 días).

    Trae headers y details actualizados del GBP parser y los
    inserta/actualiza en la DB local.
    """
    from app.scripts.sync_sale_orders_all import main_async

    logger.info("Iniciando sincronizacion de pedidos local (7 dias)...")
    budget = TurnBudget(BUTTON_TURN_WAIT_SECONDS)
    with collect_failures() as failures:
        try:
            await main_async(days=7, budget=budget)
        except Exception as e:
            failures.append(error_text(e))

    if budget.missed:
        logger.warning("Sincronizacion de pedidos: otra corrida tiene el turno")
        raise HTTPException(409, "Ya se están sincronizando los pedidos. Probá de nuevo en un minuto.")
    if failures:
        logger.error("Sincronizacion de pedidos con fallas: %s", "; ".join(failures))
        raise HTTPException(502, "No se pudieron traer todos los pedidos de GBP. Probá de nuevo en un minuto.")

    logger.info("Sincronizacion completada")
    return {
        "mensaje": "Sincronización completada exitosamente",
        "detalle": "Pedidos de los últimos 7 días sincronizados desde el ERP",
    }
