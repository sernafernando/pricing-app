from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import or_

from app.core.database import get_db
from app.models.offset_ganancia import OffsetGanancia
from app.models.offset_grupo import OffsetGrupo
from app.models.offset_grupo_consumo import OffsetGrupoConsumo
from app.models.usuario import Usuario
from app.api.deps import get_current_user, require_algun_permiso
from app.api.endpoints.offsets_ganancia._permisos import PERMISOS_LECTURA
from app.services.permisos_service import verificar_permiso
from app.services.offset_resumen_service import (
    fetch_offsets_limite_por_grupo,
    fetch_resumenes_grupo,
)

router = APIRouter()


@router.get("/offset-grupos/{grupo_id}/consumo", dependencies=[Depends(require_algun_permiso(PERMISOS_LECTURA))])
def obtener_consumo_grupo(
    grupo_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Obtiene el detalle de consumo de un grupo de offsets"""
    grupo = db.query(OffsetGrupo).filter(OffsetGrupo.id == grupo_id, OffsetGrupo.oculto.is_(False)).first()
    if not grupo:
        raise HTTPException(404, "Grupo no encontrado")

    # Obtener consumos del grupo
    consumos = (
        db.query(OffsetGrupoConsumo)
        .filter(OffsetGrupoConsumo.grupo_id == grupo_id)
        .order_by(OffsetGrupoConsumo.fecha_venta.desc())
        .limit(100)
        .all()
    )

    return {
        "grupo": {"id": grupo.id, "nombre": grupo.nombre, "descripcion": grupo.descripcion},
        "consumos": [
            {
                "id": c.id,
                "grupo_id": c.grupo_id,
                "id_operacion": c.id_operacion,
                "venta_fuera_id": c.venta_fuera_id,
                "tipo_venta": c.tipo_venta,
                "fecha_venta": c.fecha_venta.isoformat() if c.fecha_venta else None,
                "item_id": c.item_id,
                "cantidad": c.cantidad,
                "offset_id": c.offset_id,
                "monto_offset_aplicado": float(c.monto_offset_aplicado) if c.monto_offset_aplicado else 0,
                "monto_offset_usd": float(c.monto_offset_usd) if c.monto_offset_usd else None,
                "cotizacion_dolar": float(c.cotizacion_dolar) if c.cotizacion_dolar else None,
            }
            for c in consumos
        ],
    }


@router.get("/offset-grupos-resumen", dependencies=[Depends(require_algun_permiso(PERMISOS_LECTURA))])
def obtener_resumen_grupos(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Obtiene el resumen de consumo de todos los grupos con límites"""
    # Obtener grupos que tienen offsets con límites
    grupos_con_limites = (
        db.query(OffsetGrupo)
        .join(OffsetGanancia, OffsetGrupo.id == OffsetGanancia.grupo_id)
        .filter(or_(OffsetGanancia.max_unidades.isnot(None), OffsetGanancia.max_monto_usd.isnot(None)))
        .distinct()
        .all()
    )

    # Prefetch resumenes y offsets-con-límite en dos queries bounded (una por
    # tipo), en vez de resolverlos por-grupo dentro del loop.
    _grupo_ids = [g.id for g in grupos_con_limites]
    _resumenes_grupo = fetch_resumenes_grupo(db, _grupo_ids)
    # Tie-break determinístico: el offset de menor id gana (antes era .first()
    # sin ORDER BY -> no determinístico). Ver design.md §4.
    _offsets_limite = fetch_offsets_limite_por_grupo(db, _grupo_ids)

    resultado = []
    for grupo in grupos_con_limites:
        # Obtener resumen si existe
        resumen = _resumenes_grupo.get(grupo.id)

        # Obtener límites del offset (asumimos que todos los offsets del grupo tienen el mismo límite)
        offset_con_limite = _offsets_limite.get(grupo.id)

        max_unidades = offset_con_limite.max_unidades if offset_con_limite else None
        max_monto_usd = offset_con_limite.max_monto_usd if offset_con_limite else None

        if resumen:
            total_unidades = resumen.total_unidades or 0
            total_monto_usd = float(resumen.total_monto_usd or 0)

            resultado.append(
                {
                    "grupo_id": grupo.id,
                    "grupo_nombre": grupo.nombre,
                    "total_unidades": total_unidades,
                    "total_monto_ars": float(resumen.total_monto_ars or 0),
                    "total_monto_usd": total_monto_usd,
                    "cantidad_ventas": resumen.cantidad_ventas or 0,
                    "limite_alcanzado": resumen.limite_alcanzado,
                    "fecha_limite_alcanzado": resumen.fecha_limite_alcanzado.isoformat()
                    if resumen.fecha_limite_alcanzado
                    else None,
                    "max_unidades": max_unidades,
                    "max_monto_usd": max_monto_usd,
                    "porcentaje_consumido_unidades": (total_unidades / max_unidades * 100) if max_unidades else None,
                    "porcentaje_consumido_monto": (total_monto_usd / max_monto_usd * 100) if max_monto_usd else None,
                }
            )
        else:
            resultado.append(
                {
                    "grupo_id": grupo.id,
                    "grupo_nombre": grupo.nombre,
                    "total_unidades": 0,
                    "total_monto_ars": 0,
                    "total_monto_usd": 0,
                    "cantidad_ventas": 0,
                    "limite_alcanzado": None,
                    "fecha_limite_alcanzado": None,
                    "max_unidades": max_unidades,
                    "max_monto_usd": max_monto_usd,
                    "porcentaje_consumido_unidades": 0 if max_unidades else None,
                    "porcentaje_consumido_monto": 0 if max_monto_usd else None,
                }
            )

    return resultado


@router.post("/offset-grupos/{grupo_id}/recalcular")
def recalcular_consumo_grupo(
    grupo_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """
    Recalcula el consumo de un grupo desde cero.
    Lee las ventas ML, por fuera y Tienda Nube y recalcula todo el consumo del grupo, con la misma lógica que el script
    post-deploy y el recálculo del Costo D (`recalcular_consumo_grupos.recalcular_grupo`). Sin offsets aplicables no
    cambia nada.
    Soporta tanto offsets con item_id directo como filtros de grupo (marca, categoría, etc.)
    """
    if not verificar_permiso(db, current_user, "config.editar_constantes"):
        raise HTTPException(status_code=403, detail="No tienes permiso para gestionar offsets de ganancia")
    grupo = db.query(OffsetGrupo).filter(OffsetGrupo.id == grupo_id, OffsetGrupo.oculto.is_(False)).first()
    if not grupo:
        raise HTTPException(404, "Grupo no encontrado")

    # ONE rebuild: the post-deploy script's, also run by the Costo D drain (every channel, Tienda Nube included).
    from app.scripts import recalcular_consumo_grupos

    cotizacion = recalcular_consumo_grupos.obtener_cotizacion_actual(db)
    resultado = recalcular_consumo_grupos.recalcular_grupo(db, grupo.id, cotizacion, verbose=False, estricto=True)
    db.commit()
    return resultado
