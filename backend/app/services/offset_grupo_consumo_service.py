"""Rebuild of an offset group's consumption (`offset_grupo_consumo`, `offset_grupo_resumen`) from its sales, shared by
the group's "recalcular" endpoint (`api.endpoints.offsets_ganancia._consumo_grupos`) and the dated Costo D change
(`app.services.costo_d_recalculo`): a % of cost offset on por fuera sales reads their Costo D."""

from typing import Any, Callable, List, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.cur_exch_history import CurExchHistory
from app.models.offset_ganancia import OFFSET_APLICA, OffsetGanancia
from app.models.offset_grupo import OffsetGrupo
from app.models.offset_grupo_consumo import OffsetGrupoConsumo, OffsetGrupoResumen
from app.models.offset_grupo_filtro import OffsetGrupoFiltro
from app.services import offset_costo_desconocido
from app.services.ventas_fuera_pdf.ventas import TIPO_VENTA_OFFSET, VENTAS_FUERA_OFFSETS_SQL, monto_offset_pdf


def reconstruir_consumo_grupo(db: Session, grupo: OffsetGrupo) -> dict:
    """Deletes the group's consumption and rebuilds it from its sales (ML, por fuera and Tienda Nube), with its summary and each
    offset's `monto_consumido`. Does not commit: the endpoint commits it; the dated Costo D change
    (`app.services.costo_d_recalculo`) runs it inside the constants' transaction."""
    grupo_id = grupo.id
    # Obtener offsets del grupo
    offsets_grupo = db.query(OffsetGanancia).filter(OffsetGanancia.grupo_id == grupo_id, OFFSET_APLICA).all()

    if not offsets_grupo:
        # No applicable offset: a no-op, its stored consumption stays as it was (the endpoint's behaviour before the
        # rebuild moved here, where the deletion was rolled back).
        return {"mensaje": "No hay offsets en este grupo", "consumos_creados": 0}

    # Eliminar consumos existentes del grupo
    db.query(OffsetGrupoConsumo).filter(OffsetGrupoConsumo.grupo_id == grupo_id).delete()

    # Obtener filtros del grupo
    filtros_grupo = db.query(OffsetGrupoFiltro).filter(OffsetGrupoFiltro.grupo_id == grupo_id).all()

    # Determinar fecha de inicio (la más antigua de los offsets)
    fecha_inicio = min(o.fecha_desde for o in offsets_grupo)

    # Obtener item_ids directos de los offsets
    item_ids_directos = [o.item_id for o in offsets_grupo if o.item_id]

    # Obtener tipo cambio actual para conversiones (primero tipo_cambio, fallback CurExchHistory)
    from app.models.tipo_cambio import TipoCambio

    tc = db.query(TipoCambio).filter(TipoCambio.moneda == "USD").order_by(TipoCambio.fecha.desc()).first()
    if tc and tc.venta:
        cotizacion = float(tc.venta)
    else:
        tc_actual = db.query(CurExchHistory).order_by(CurExchHistory.ceh_cd.desc()).first()
        cotizacion = float(tc_actual.ceh_exchange) if tc_actual else 1000.0

    consumos_creados = 0
    total_unidades = 0
    total_monto_ars = 0
    total_monto_usd = 0
    operaciones_procesadas = set()  # Para evitar duplicados

    # Tomar el primer offset del grupo para obtener tipo y valores (asumimos todos tienen el mismo tipo)
    offset_ref = offsets_grupo[0]

    def calcular_monto_offset(offset, cantidad, costo, cot):
        """Calcula el monto del offset según su tipo"""
        if offset.tipo_offset == "monto_fijo":
            monto_offset = float(offset.monto or 0)
            if offset.moneda == "USD":
                return monto_offset * cot, monto_offset
            else:
                return monto_offset, monto_offset / cot if cot > 0 else 0
        elif offset.tipo_offset == "monto_por_unidad":
            monto_por_u = float(offset.monto or 0)
            if offset.moneda == "USD":
                return monto_por_u * cantidad * cot, monto_por_u * cantidad
            else:
                return monto_por_u * cantidad, monto_por_u * cantidad / cot if cot > 0 else 0
        elif offset.tipo_offset == "porcentaje_costo":
            porcentaje = float(offset.porcentaje or 0)
            monto_ars = costo * (porcentaje / 100)
            return monto_ars, monto_ars / cot if cot > 0 else 0
        return 0, 0

    def venta_matchea_filtros(marca, categoria, item_id):
        """Verifica si una venta matchea con algún filtro del grupo"""
        if not filtros_grupo:
            return False
        for f in filtros_grupo:
            matchea = True
            if f.marca and f.marca != marca:
                matchea = False
            if f.categoria and f.categoria != categoria:
                matchea = False
            if f.item_id and f.item_id != item_id:
                matchea = False
            if matchea:
                return True
        return False

    # ============================================
    # Procesar ventas ML con item_ids directos
    # ============================================
    if item_ids_directos:
        ventas_ml_query = text("""
            SELECT
                m.id_operacion,
                m.fecha_venta,
                m.item_id,
                m.cantidad,
                m.costo_total_sin_iva,
                m.cotizacion_dolar,
                m.marca,
                m.categoria
            FROM ml_ventas_metricas m
            WHERE m.item_id = ANY(:item_ids)
            AND m.fecha_venta >= :fecha_inicio
            ORDER BY m.fecha_venta
        """)

        ventas_ml = db.execute(
            ventas_ml_query, {"item_ids": item_ids_directos, "fecha_inicio": fecha_inicio}
        ).fetchall()

        for venta in ventas_ml:
            offset_aplicable = next((o for o in offsets_grupo if o.item_id == venta.item_id), None)
            if not offset_aplicable:
                continue

            cot = float(venta.cotizacion_dolar) if venta.cotizacion_dolar else cotizacion
            if offset_costo_desconocido.omitir(offset_aplicable, venta.costo_total_sin_iva, "ml", venta.id_operacion):
                continue  # unknown cost: no cost-percentage consumption (costo SI interface §7)
            costo = float(venta.costo_total_sin_iva) if venta.costo_total_sin_iva else 0
            monto_offset_ars, monto_offset_usd = calcular_monto_offset(offset_aplicable, venta.cantidad, costo, cot)

            if monto_offset_ars == 0 and monto_offset_usd == 0:
                continue

            consumo = OffsetGrupoConsumo(
                grupo_id=grupo_id,
                id_operacion=venta.id_operacion,
                tipo_venta="ml",
                fecha_venta=venta.fecha_venta,
                item_id=venta.item_id,
                cantidad=venta.cantidad,
                offset_id=offset_aplicable.id,
                monto_offset_aplicado=monto_offset_ars,
                monto_offset_usd=monto_offset_usd,
                cotizacion_dolar=cot,
            )
            db.add(consumo)
            operaciones_procesadas.add(("ml", venta.id_operacion))
            consumos_creados += 1
            total_unidades += venta.cantidad
            total_monto_ars += monto_offset_ars
            total_monto_usd += monto_offset_usd

    # ============================================
    # Procesar ventas ML con filtros de grupo
    # ============================================
    if filtros_grupo:
        # Construir query dinámica basada en filtros (parametrizada para evitar SQLi)
        condiciones_filtro = []
        filtro_params = {"fecha_inicio": fecha_inicio}
        for idx, f in enumerate(filtros_grupo):
            conds = []
            if f.marca:
                key = f"ml_marca_{idx}"
                conds.append(f"m.marca = :{key}")
                filtro_params[key] = f.marca
            if f.categoria:
                key = f"ml_cat_{idx}"
                conds.append(f"m.categoria = :{key}")
                filtro_params[key] = f.categoria
            if f.item_id:
                key = f"ml_item_{idx}"
                conds.append(f"m.item_id = :{key}")
                filtro_params[key] = f.item_id
            if conds:
                condiciones_filtro.append(f"({' AND '.join(conds)})")

        if condiciones_filtro:
            where_filtros = " OR ".join(condiciones_filtro)
            ventas_ml_filtros_query = text(f"""
                SELECT
                    m.id_operacion,
                    m.fecha_venta,
                    m.item_id,
                    m.cantidad,
                    m.costo_total_sin_iva,
                    m.cotizacion_dolar,
                    m.marca,
                    m.categoria
                FROM ml_ventas_metricas m
                WHERE ({where_filtros})
                AND m.fecha_venta >= :fecha_inicio
                ORDER BY m.fecha_venta
            """)

            ventas_ml_filtros = db.execute(ventas_ml_filtros_query, filtro_params).fetchall()

            for venta in ventas_ml_filtros:
                # Skip si ya se procesó
                if ("ml", venta.id_operacion) in operaciones_procesadas:
                    continue

                cot = float(venta.cotizacion_dolar) if venta.cotizacion_dolar else cotizacion
                if offset_costo_desconocido.omitir(offset_ref, venta.costo_total_sin_iva, "ml", venta.id_operacion):
                    continue  # unknown cost: no cost-percentage consumption (costo SI interface §7)
                costo = float(venta.costo_total_sin_iva) if venta.costo_total_sin_iva else 0
                monto_offset_ars, monto_offset_usd = calcular_monto_offset(offset_ref, venta.cantidad, costo, cot)

                if monto_offset_ars == 0 and monto_offset_usd == 0:
                    continue

                consumo = OffsetGrupoConsumo(
                    grupo_id=grupo_id,
                    id_operacion=venta.id_operacion,
                    tipo_venta="ml",
                    fecha_venta=venta.fecha_venta,
                    item_id=venta.item_id,
                    cantidad=venta.cantidad,
                    offset_id=offset_ref.id,
                    monto_offset_aplicado=monto_offset_ars,
                    monto_offset_usd=monto_offset_usd,
                    cotizacion_dolar=cot,
                )
                db.add(consumo)
                operaciones_procesadas.add(("ml", venta.id_operacion))
                consumos_creados += 1
                total_unidades += venta.cantidad
                total_monto_ars += monto_offset_ars
                total_monto_usd += monto_offset_usd

    # ============================================
    # Procesar ventas fuera de ML con item_ids directos (las líneas de los PDF, VPF T4)
    # ============================================
    if item_ids_directos:
        ventas_fuera_query = text(f"""
            SELECT
                v.id,
                v.fecha_venta,
                v.item_id,
                v.cantidad,
                v.tipo_documento,
                v.costo_total,
                v.cotizacion_dolar,
                v.marca,
                v.categoria
            FROM {VENTAS_FUERA_OFFSETS_SQL} v
            WHERE v.item_id = ANY(:item_ids)
            AND v.fecha_venta >= :fecha_inicio
            ORDER BY v.fecha_venta
        """)

        ventas_fuera = db.execute(
            ventas_fuera_query, {"item_ids": item_ids_directos, "fecha_inicio": fecha_inicio}
        ).fetchall()

        for venta in ventas_fuera:
            offset_aplicable = next((o for o in offsets_grupo if o.item_id == venta.item_id), None)
            if not offset_aplicable:
                continue

            cot = float(venta.cotizacion_dolar) if venta.cotizacion_dolar else cotizacion
            if offset_costo_desconocido.omitir(offset_aplicable, venta.costo_total, "fuera", venta.id):
                continue  # unknown cost: no cost-percentage consumption (costo SI interface §7)
            costo = float(venta.costo_total) if venta.costo_total else 0
            cantidad = int(venta.cantidad)
            monto_offset_ars, monto_offset_usd = monto_offset_pdf(
                offset_aplicable.tipo_offset,
                venta.tipo_documento,
                calcular_monto_offset(offset_aplicable, cantidad, costo, cot),
            )

            if monto_offset_ars == 0 and monto_offset_usd == 0:
                continue

            consumo = OffsetGrupoConsumo(
                grupo_id=grupo_id,
                venta_fuera_id=venta.id,
                tipo_venta=TIPO_VENTA_OFFSET,
                fecha_venta=venta.fecha_venta,
                item_id=venta.item_id,
                cantidad=cantidad,
                offset_id=offset_aplicable.id,
                monto_offset_aplicado=monto_offset_ars,
                monto_offset_usd=monto_offset_usd,
                cotizacion_dolar=cot,
            )
            db.add(consumo)
            operaciones_procesadas.add(("fuera", venta.id))
            consumos_creados += 1
            total_unidades += cantidad
            total_monto_ars += monto_offset_ars
            total_monto_usd += monto_offset_usd

    # ============================================
    # Procesar ventas fuera de ML con filtros de grupo
    # ============================================
    if filtros_grupo:
        condiciones_filtro = []
        filtro_params_fuera = {"fecha_inicio": fecha_inicio}
        for idx, f in enumerate(filtros_grupo):
            conds = []
            if f.marca:
                key = f"fuera_marca_{idx}"
                conds.append(f"v.marca = :{key}")
                filtro_params_fuera[key] = f.marca
            if f.categoria:
                key = f"fuera_cat_{idx}"
                conds.append(f"v.categoria = :{key}")
                filtro_params_fuera[key] = f.categoria
            if f.item_id:
                key = f"fuera_item_{idx}"
                conds.append(f"v.item_id = :{key}")
                filtro_params_fuera[key] = f.item_id
            if conds:
                condiciones_filtro.append(f"({' AND '.join(conds)})")

        if condiciones_filtro:
            where_filtros = " OR ".join(condiciones_filtro)
            ventas_fuera_filtros_query = text(f"""
                SELECT
                    v.id,
                    v.fecha_venta,
                    v.item_id,
                    v.cantidad,
                    v.tipo_documento,
                    v.costo_total,
                    v.cotizacion_dolar,
                    v.marca,
                    v.categoria
                FROM {VENTAS_FUERA_OFFSETS_SQL} v
                WHERE ({where_filtros})
                AND v.fecha_venta >= :fecha_inicio
                ORDER BY v.fecha_venta
            """)

            ventas_fuera_filtros = db.execute(ventas_fuera_filtros_query, filtro_params_fuera).fetchall()

            for venta in ventas_fuera_filtros:
                if ("fuera", venta.id) in operaciones_procesadas:
                    continue

                cot = float(venta.cotizacion_dolar) if venta.cotizacion_dolar else cotizacion
                if offset_costo_desconocido.omitir(offset_ref, venta.costo_total, "fuera", venta.id):
                    continue  # unknown cost: no cost-percentage consumption (costo SI interface §7)
                costo = float(venta.costo_total) if venta.costo_total else 0
                cantidad = int(venta.cantidad)
                monto_offset_ars, monto_offset_usd = monto_offset_pdf(
                    offset_ref.tipo_offset,
                    venta.tipo_documento,
                    calcular_monto_offset(offset_ref, cantidad, costo, cot),
                )

                if monto_offset_ars == 0 and monto_offset_usd == 0:
                    continue

                consumo = OffsetGrupoConsumo(
                    grupo_id=grupo_id,
                    venta_fuera_id=venta.id,
                    tipo_venta=TIPO_VENTA_OFFSET,
                    fecha_venta=venta.fecha_venta,
                    item_id=venta.item_id,
                    cantidad=cantidad,
                    offset_id=offset_ref.id,
                    monto_offset_aplicado=monto_offset_ars,
                    monto_offset_usd=monto_offset_usd,
                    cotizacion_dolar=cot,
                )
                db.add(consumo)
                operaciones_procesadas.add(("fuera", venta.id))
                consumos_creados += 1
                total_unidades += cantidad
                total_monto_ars += monto_offset_ars
                total_monto_usd += monto_offset_usd

    # Tienda Nube: the script's own rows (`consumos_tienda_nube`), so a rebuild here never drops them
    if offset_ref.aplica_tienda_nube:
        for consumo in consumos_tienda_nube(
            db,
            grupo_id,
            offsets_grupo,
            filtros_grupo,
            item_ids_directos,
            fecha_inicio,
            cotizacion,
            calcular_monto_offset,
        ):
            consumos_creados += 1
            total_unidades += consumo.cantidad
            total_monto_ars += consumo.monto_offset_aplicado
            total_monto_usd += consumo.monto_offset_usd

    # Actualizar o crear resumen
    resumen = db.query(OffsetGrupoResumen).filter(OffsetGrupoResumen.grupo_id == grupo_id).first()

    # Verificar si se alcanzó algún límite
    offset_con_limite = next((o for o in offsets_grupo if o.max_unidades or o.max_monto_usd), None)

    limite_alcanzado = None
    if offset_con_limite:
        if offset_con_limite.max_unidades and total_unidades >= offset_con_limite.max_unidades:
            limite_alcanzado = "unidades"
        elif offset_con_limite.max_monto_usd and total_monto_usd >= offset_con_limite.max_monto_usd:
            limite_alcanzado = "monto"

    if resumen:
        resumen.total_unidades = total_unidades
        resumen.total_monto_ars = total_monto_ars
        resumen.total_monto_usd = total_monto_usd
        resumen.cantidad_ventas = consumos_creados
        resumen.limite_alcanzado = limite_alcanzado
    else:
        resumen = OffsetGrupoResumen(
            grupo_id=grupo_id,
            total_unidades=total_unidades,
            total_monto_ars=total_monto_ars,
            total_monto_usd=total_monto_usd,
            cantidad_ventas=consumos_creados,
            limite_alcanzado=limite_alcanzado,
        )
        db.add(resumen)

    # Actualizar monto_consumido en todos los offsets del grupo
    for offset in offsets_grupo:
        offset.monto_consumido = total_monto_ars

    return {
        "mensaje": f"Recálculo completado para grupo {grupo.nombre}",
        "consumos_creados": consumos_creados,
        "total_unidades": total_unidades,
        "total_monto_ars": total_monto_ars,
        "total_monto_usd": total_monto_usd,
        "limite_alcanzado": limite_alcanzado,
    }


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
    `app.scripts.recalcular_consumo_grupos` and `reconstruir_consumo_grupo`, so a rebuild never drops them."""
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
