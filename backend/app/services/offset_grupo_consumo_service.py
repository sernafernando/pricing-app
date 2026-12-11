"""Helpers of the one offset group rebuild, `app.scripts.recalcular_consumo_grupos.recalcular_grupo` (run by the
post-deploy script, the group's "Recalcular" endpoint and the dated Costo D drain): the group filters' SQL and match,
and its Tienda Nube consumption (`consumos_tienda_nube`)."""

from typing import Any, Callable, List, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.offset_ganancia import OffsetGanancia
from app.models.offset_grupo_consumo import OffsetGrupoConsumo
from app.models.offset_grupo_filtro import OffsetGrupoFiltro
from app.services import offset_costo_desconocido


def construir_condicion_filtros(filtros, tabla_alias="m"):
    """
    Construye condiciones SQL para los filtros del grupo.
    Los filtros se combinan con OR entre sí, y dentro de cada filtro se combinan con AND.
    """
    if not filtros:
        return None, {}

    condiciones = []
    params = {}

    for i, filtro in enumerate(filtros):
        subcondiciones = []
        if filtro.marca:
            subcondiciones.append(f"{tabla_alias}.marca = :filtro_marca_{i}")
            params[f"filtro_marca_{i}"] = filtro.marca
        if filtro.categoria:
            subcondiciones.append(f"{tabla_alias}.categoria = :filtro_categoria_{i}")
            params[f"filtro_categoria_{i}"] = filtro.categoria
        if filtro.subcategoria_id:
            # Para subcategoría necesitamos hacer join con productos_erp
            subcondiciones.append(
                f"{tabla_alias}.item_id IN (SELECT item_id FROM productos_erp WHERE subcategoria_id = :filtro_subcat_{i})"
            )
            params[f"filtro_subcat_{i}"] = filtro.subcategoria_id
        if filtro.item_id:
            subcondiciones.append(f"{tabla_alias}.item_id = :filtro_item_{i}")
            params[f"filtro_item_{i}"] = filtro.item_id

        if subcondiciones:
            condiciones.append("(" + " AND ".join(subcondiciones) + ")")

    if condiciones:
        return "(" + " OR ".join(condiciones) + ")", params

    return None, {}


def venta_matchea_filtro(venta, filtro):
    """
    Verifica si una venta matchea con un filtro específico.
    Todos los campos del filtro que no son None deben coincidir.
    """
    if filtro.marca and venta.marca != filtro.marca:
        return False
    if filtro.categoria and venta.categoria != filtro.categoria:
        return False
    if filtro.item_id and venta.item_id != filtro.item_id:
        return False
    # subcategoria_id no se puede verificar aquí sin join adicional
    return True


def consumos_tienda_nube(
    db: Session,
    grupo_id: int,
    offsets_grupo: List[OffsetGanancia],
    filtros_grupo: List[OffsetGrupoFiltro],
    item_ids: List[int],
    fecha_inicio: Any,
    cotizacion: float,
    calcular_monto_offset: Callable[..., Tuple[Any, Any]],
) -> List[OffsetGrupoConsumo]:
    """The group's Tienda Nube consumption rows, added to the session (no commit), from `fecha_inicio`: shared by
    the one rebuild, `app.scripts.recalcular_consumo_grupos.recalcular_grupo`, so a rebuild never drops them."""
    creados: List[OffsetGrupoConsumo] = []
    condicion_filtros_tn, params_filtros_tn = construir_condicion_filtros(filtros_grupo, "t")

    if item_ids and condicion_filtros_tn:
        where_clause_tn = f"(t.item_id = ANY(:item_ids) OR {condicion_filtros_tn})"
    elif item_ids:
        where_clause_tn = "t.item_id = ANY(:item_ids)"
    elif condicion_filtros_tn:
        where_clause_tn = condicion_filtros_tn
    else:
        where_clause_tn = "1=0"

    query_params_tn = {"fecha_inicio": fecha_inicio}
    if item_ids:
        query_params_tn["item_ids"] = item_ids
    query_params_tn.update(params_filtros_tn)

    ventas_tn_query = text(f"""
        SELECT
            t.id,
            t.it_transaction,
            t.fecha_venta,
            t.item_id,
            t.marca,
            t.categoria,
            t.cantidad,
            t.costo_total,
            t.cotizacion_dolar
        FROM ventas_tienda_nube_metricas t
        WHERE {where_clause_tn}
        AND t.fecha_venta >= :fecha_inicio
        ORDER BY t.fecha_venta
    """)

    ventas_tn = db.execute(ventas_tn_query, query_params_tn).fetchall()

    for venta in ventas_tn:
        offset_aplicable = next((o for o in offsets_grupo if o.item_id == venta.item_id), None)

        if not offset_aplicable and filtros_grupo:
            for filtro in filtros_grupo:
                if venta_matchea_filtro(venta, filtro):
                    offset_aplicable = offsets_grupo[0] if offsets_grupo else None
                    break

        if not offset_aplicable:
            continue

        cot = float(venta.cotizacion_dolar) if venta.cotizacion_dolar else cotizacion
        if offset_costo_desconocido.omitir(offset_aplicable, venta.costo_total, "tienda_nube", venta.id):
            continue  # unknown cost: no cost-percentage consumption (costo SI interface §7)
        costo = float(venta.costo_total) if venta.costo_total else 0
        cantidad = int(venta.cantidad) if venta.cantidad else 0
        monto_offset_ars, monto_offset_usd = calcular_monto_offset(offset_aplicable, cantidad, costo, cot)

        consumo = OffsetGrupoConsumo(
            grupo_id=grupo_id,
            venta_fuera_id=venta.id,  # Reutilizamos este campo para TN
            tipo_venta="tienda_nube",
            fecha_venta=venta.fecha_venta,
            item_id=venta.item_id,
            cantidad=cantidad,
            offset_id=offset_aplicable.id,
            monto_offset_aplicado=monto_offset_ars,
            monto_offset_usd=monto_offset_usd,
            cotizacion_dolar=cot,
        )
        db.add(consumo)
        creados.append(consumo)
    return creados
