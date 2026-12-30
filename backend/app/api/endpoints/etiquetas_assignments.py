"""
Endpoints de asignación y toggle de atributos en etiquetas de envío.

Incluye:
- Asignar/desasignar logística (individual y masivo)
- Asignar/desasignar transporte (masivo)
- Cambiar fecha de envío
- Costo override
- Visita cobrada (cancelled Flex sale)
- Toggle turbo (individual y masivo)
- Toggle lluvia (individual y masivo)
- Flag de envío (individual y masivo)
- Retornado (individual y masivo)
"""

from datetime import datetime, UTC
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sse import sse_publish_bg
from app.api.deps import get_current_user
from app.models.usuario import Usuario
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.transporte import Transporte
from app.models.operador import Operador
from app.models.operador_actividad import OperadorActividad
from app.services import sale_shipments
from app.services.cancelled_in_transit import marks
from app.services.etiquetas.logistica_historial_consulta import (
    historial_de_etiqueta,
    motivo_no_deshacer,
    ultimo_cambio,
)
from app.services.etiquetas import logistica_deshacer_masivo, zonas_apagadas
from app.services.etiquetas.logistica_a_designar import ids_a_designar, sin_logistica
from app.services.etiquetas.logistica_historial_origen import marcar_origen_logistica
from app.services.ml_ventas_desglose.flex_cancelado import cancelados_de_etiquetas

from app.api.endpoints.etiquetas_shared import (
    _check_permiso,
    _check_any_permiso,
    FLAG_ENVIO_VALIDOS,
    AsignarLogisticaRequest,
    AsignarMasivoRequest,
    AsignarTransporteMasivoRequest,
    CambiarFechaMasivoRequest,
    CambiarFechaRequest,
    CostoOverrideRequest,
    DeshacerLogisticaMasivoRequest,
    DeshacerLogisticaRequest,
    DeshacerMasivoResponse,
    FlagEnvioMasivoRequest,
    FlagEnvioRequest,
    HistorialLogisticaResponse,
    OperacionMasivaLogistica,
    RetornadoMasivoRequest,
    ShippingIdsRequest,
    VisitaCobradaRequest,
)

router = APIRouter()


@router.put(
    "/etiquetas-envio/{shipping_id}/logistica",
    response_model=dict,
    summary="Asignar logística a una etiqueta",
)
def asignar_logistica(
    shipping_id: str,
    payload: AsignarLogisticaRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """Asigna o desasigna la logística de una etiqueta."""
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")

    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    if payload.logistica_id is not None:
        logistica = db.query(Logistica).filter(Logistica.id == payload.logistica_id, Logistica.activa.is_(True)).first()
        if not logistica:
            raise HTTPException(404, "Logística no encontrada o inactiva")
        if etiqueta.logistica_id != logistica.id and not payload.asignar_igual:
            try:
                zonas_apagadas.preguntar_etiqueta(db, logistica, shipping_id)
            except zonas_apagadas.FueraDeZona as error:
                raise HTTPException(409, detail=error.detail) from error

    marcar_origen_logistica(db, "asignar", usuario_id=current_user.id)
    etiqueta.logistica_id = payload.logistica_id
    # PR8: the `marcar_stale` hook that used to live here is gone. The
    # `etiquetas_envio` triggers (ventas-ml-rediseno PR5) capture this same
    # write and enqueue the affected orders themselves, in this very
    # transaction -- an explicit call here would be a second, weaker copy
    # of that rule, and one that a new write path could silently forget.
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {"ok": True, "shipping_id": shipping_id, "logistica_id": payload.logistica_id}


@router.get(
    "/etiquetas-envio/{shipping_id}/logistica/historial",
    response_model=HistorialLogisticaResponse,
    summary="Historial de cambios de logística de una etiqueta",
)
def historial_logistica(
    shipping_id: str,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> HistorialLogisticaResponse:
    """
    Cambios de logística de una etiqueta, del más nuevo al más viejo (hasta 200),
    y si el último se puede deshacer. No mira el permiso de deshacer: eso lo
    resuelve el frontend con envios_flex.asignar_logistica.
    """
    _check_permiso(db, current_user, "envios_flex.ver")

    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    return HistorialLogisticaResponse(**historial_de_etiqueta(db, etiqueta))


@router.post(
    "/etiquetas-envio/{shipping_id}/logistica/deshacer",
    response_model=dict,
    summary="Deshacer el último cambio de logística de una etiqueta",
)
def deshacer_logistica(
    shipping_id: str,
    payload: Optional[DeshacerLogisticaRequest] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Vuelve la etiqueta a la logística anterior de su último cambio registrado
    (origen "deshacer"). Deshacer dos veces seguidas alterna: el deshacer es el
    nuevo último cambio.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")

    # Row lock: two concurrent undos (or an undo racing an assignment) must not both pass the check below.
    etiqueta = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id == shipping_id)
        .with_for_update(of=EtiquetaEnvio)
        .first()
    )
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    ultimo = ultimo_cambio(db, shipping_id)
    motivo = motivo_no_deshacer(db, etiqueta, ultimo)
    if motivo is not None:
        db.rollback()
        raise HTTPException(409, motivo)

    operador_id = payload.operador_id if payload else None
    if operador_id is not None:
        operador = db.query(Operador).filter(Operador.id == operador_id, Operador.activo.is_(True)).first()
        if not operador:
            db.rollback()
            raise HTTPException(404, "Operador no encontrado o inactivo")
    marcar_origen_logistica(db, "deshacer", usuario_id=current_user.id, operador_id=operador_id)
    destino = ultimo.logistica_anterior_id
    etiqueta.logistica_id = destino
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {"ok": True, "shipping_id": shipping_id, "logistica_id": destino}


def _operador_activo_o_404(db: Session, operador_id: Optional[int]) -> None:
    if operador_id is None:
        return
    operador = db.query(Operador).filter(Operador.id == operador_id, Operador.activo.is_(True)).first()
    if not operador:
        raise HTTPException(404, "Operador no encontrado o inactivo")


def _cerrar_deshacer_masivo(db: Session, resultado: logistica_deshacer_masivo.Resultado) -> DeshacerMasivoResponse:
    db.commit()
    if resultado.revertidas:
        sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    return DeshacerMasivoResponse(**resultado.a_dict())


@router.post(
    "/etiquetas-envio/deshacer-logistica-masivo",
    response_model=DeshacerMasivoResponse,
    summary="Deshacer el último cambio de logística de varias etiquetas",
)
def deshacer_logistica_masivo(
    payload: DeshacerLogisticaMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> DeshacerMasivoResponse:
    """
    Cada etiqueta seleccionada vuelve a la logística que tenía antes de SU último
    cambio, con la misma regla que el deshacer individual. Las que no se pueden
    deshacer se saltean y se informan agrupadas por motivo.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")
    _operador_activo_o_404(db, payload.operador_id)

    resultado = logistica_deshacer_masivo.deshacer_seleccion(
        db, payload.shipping_ids, usuario_id=current_user.id, operador_id=payload.operador_id
    )
    return _cerrar_deshacer_masivo(db, resultado)


@router.get(
    "/etiquetas-envio/operaciones-masivas-logistica",
    response_model=List[OperacionMasivaLogistica],
    summary="Últimas asignaciones masivas de logística",
)
def operaciones_masivas_logistica(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> List[OperacionMasivaLogistica]:
    """Las últimas asignaciones masivas (quién, cuándo, logística destino, cuántas etiquetas cambió)."""
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")
    return [OperacionMasivaLogistica(**op) for op in logistica_deshacer_masivo.listar_operaciones(db)]


@router.post(
    "/etiquetas-envio/operaciones-masivas-logistica/{operacion_id}/deshacer",
    response_model=DeshacerMasivoResponse,
    summary="Deshacer una asignación masiva de logística entera",
)
def deshacer_operacion_masiva_logistica(
    operacion_id: int,
    payload: Optional[DeshacerLogisticaRequest] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> DeshacerMasivoResponse:
    """
    Vuelve cada etiqueta de la operación a la logística que tenía antes de ella.
    Una etiqueta que cambió de logística después de la operación no se toca: se
    saltea y se informa.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")
    operador_id = payload.operador_id if payload else None
    _operador_activo_o_404(db, operador_id)

    filas = logistica_deshacer_masivo.filas_de_operacion(db, operacion_id)
    if filas is None:
        raise HTTPException(404, "Operación masiva no encontrada")
    resultado = logistica_deshacer_masivo.deshacer_operacion(
        db, filas, usuario_id=current_user.id, operador_id=operador_id
    )
    return _cerrar_deshacer_masivo(db, resultado)


@router.put(
    "/etiquetas-envio/{shipping_id}/fecha",
    response_model=dict,
    summary="Cambiar fecha de envío (reprogramar)",
)
def cambiar_fecha(
    shipping_id: str,
    payload: CambiarFechaRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """Reprograma la fecha de envío de una etiqueta."""
    _check_permiso(db, current_user, "envios_flex.cambiar_fecha")

    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    etiqueta.fecha_envio = payload.fecha_envio
    # PR8: the `marcar_stale` hook that used to live here is gone. The
    # `etiquetas_envio` triggers (ventas-ml-rediseno PR5) capture this same
    # write and enqueue the affected orders themselves, in this very
    # transaction -- an explicit call here would be a second, weaker copy
    # of that rule, and one that a new write path could silently forget.
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {"ok": True, "shipping_id": shipping_id, "fecha_envio": str(payload.fecha_envio)}


@router.put(
    "/etiquetas-envio/{shipping_id}/costo",
    response_model=dict,
    summary="Establecer o quitar costo override de una etiqueta",
)
def set_costo_override(
    shipping_id: str,
    payload: CostoOverrideRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Establece un costo manual (override) para una etiqueta de envío.

    Si costo es None, elimina el override y vuelve al costo calculado
    automáticamente por logistica_costo_cordon.

    Requiere envios_flex.config y operador autenticado con PIN.
    Registra la acción en operador_actividad para auditoría.
    """
    _check_permiso(db, current_user, "envios_flex.config")

    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    # Validar operador activo
    operador = db.query(Operador).filter(Operador.id == payload.operador_id, Operador.activo.is_(True)).first()
    if not operador:
        raise HTTPException(404, "Operador no encontrado o inactivo")

    valor_anterior = float(etiqueta.costo_override) if etiqueta.costo_override is not None else None
    etiqueta.costo_override = payload.costo

    # Registrar actividad del operador
    actividad = OperadorActividad(
        operador_id=payload.operador_id,
        usuario_id=current_user.id,
        tab_key="envios-flex",
        accion="costo_override",
        detalle={
            "shipping_id": shipping_id,
            "costo_anterior": valor_anterior,
            "costo_nuevo": payload.costo,
        },
    )
    db.add(actividad)

    # PR8: the `marcar_stale` hook that used to live here is gone. The
    # `etiquetas_envio` triggers (ventas-ml-rediseno PR5) capture this same
    # write and enqueue the affected orders themselves, in this very
    # transaction -- an explicit call here would be a second, weaker copy
    # of that rule, and one that a new write path could silently forget.
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "shipping_id": shipping_id,
        "costo_override": payload.costo,
    }


@router.put(
    "/etiquetas-envio/{shipping_id}/visita-cobrada",
    response_model=dict,
    summary="Decir si fueron hasta la casa del cliente de una venta Flex cancelada",
)
def set_visita_cobrada(
    shipping_id: str,
    payload: VisitaCobradaRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """Ticked, the logistics charges the shipment although the sale was cancelled. The answer ML already gives is not
    stored: it goes back to "nobody decided", so what ML learns later still counts.

    The same gate as the manual cost: envios_flex.config and an operator with PIN, with its record in
    operador_actividad. The triggers of `etiquetas_envio` recompute the sales of the shipment.
    """
    _check_permiso(db, current_user, "envios_flex.config")

    etiqueta = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id == shipping_id)
        .with_for_update(of=EtiquetaEnvio)
        .first()
    )
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")
    operador = db.query(Operador).filter(Operador.id == payload.operador_id, Operador.activo.is_(True)).first()
    if not operador:
        raise HTTPException(404, "Operador no encontrado o inactivo")
    envio = cancelados_de_etiquetas(db, EtiquetaEnvio.shipping_id == shipping_id).get(shipping_id)
    if envio is None:
        raise HTTPException(409, "Solo se tilda un envío Flex de una venta cancelada que no se entregó")

    nuevo = payload.visita_cobrada
    if nuevo != envio.se_cobra:
        lo_dice_ml = nuevo == (envio.visita_ml is not None)
        etiqueta.visita_cobrada = None if lo_dice_ml else nuevo
        etiqueta.visita_cobrada_at = None if lo_dice_ml else datetime.now(UTC)
        etiqueta.visita_cobrada_usuario_id = None if lo_dice_ml else current_user.id
        db.add(
            OperadorActividad(
                operador_id=payload.operador_id,
                usuario_id=current_user.id,
                tab_key="envios-flex",
                accion="visita_cobrada",
                detalle={"shipping_id": shipping_id, "anterior": envio.se_cobra, "nuevo": nuevo},
            )
        )
        db.commit()
        sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    de_una_persona = etiqueta.visita_cobrada is not None
    return {
        "ok": True,
        "shipping_id": shipping_id,
        "visita_cobrada": nuevo,
        "visita_cobrada_at": str(etiqueta.visita_cobrada_at) if de_una_persona else None,
        "visita_cobrada_usuario_nombre": db.query(Usuario.nombre)
        .filter(Usuario.id == etiqueta.visita_cobrada_usuario_id)
        .scalar()
        if de_una_persona
        else None,
    }


@router.put(
    "/etiquetas-envio/asignar-masivo",
    response_model=dict,
    summary="Asignar logística a múltiples etiquetas",
)
def asignar_masivo(
    payload: AsignarMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """Asigna la misma logística a un lote de etiquetas."""
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")

    # Verificar que la logística existe
    logistica = db.query(Logistica).filter(Logistica.id == payload.logistica_id, Logistica.activa.is_(True)).first()
    if not logistica:
        raise HTTPException(404, "Logística no encontrada o inactiva")

    # Update masivo. With solo_sin_logistica the filter lives in the same UPDATE, so a label assigned
    # between the overwrite warning and this call is still skipped.
    marcar_origen_logistica(db, "masivo", usuario_id=current_user.id)
    pedidas = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
    # Row locks in shipping_id order, the same order as the mass undo: concurrent writes of the same labels
    # queue instead of deadlocking, and the skipped count below cannot drift before the UPDATE.
    pedidas.order_by(EtiquetaEnvio.shipping_id).with_for_update(of=EtiquetaEnvio).with_entities(
        EtiquetaEnvio.shipping_id
    ).all()
    salteadas = 0
    if payload.solo_sin_logistica:
        # Labels already on the target are neither changed nor skipped: nothing would happen to them.
        libres = sin_logistica(ids_a_designar(db))
        salteadas = pedidas.filter(~libres, EtiquetaEnvio.logistica_id != payload.logistica_id).count()
        pedidas = pedidas.filter(libres)
    # A label of a zone this logistics does not do keeps what it had, and the answer says which ones: `asignar_igual`
    # is for those, asked again.
    afuera: dict[str, str] = {}
    if not payload.asignar_igual:
        cambian = pedidas.filter(
            or_(EtiquetaEnvio.logistica_id.is_(None), EtiquetaEnvio.logistica_id != payload.logistica_id)
        ).with_entities(EtiquetaEnvio.shipping_id)
        afuera = zonas_apagadas.etiquetas_fuera_de_zona(db, payload.logistica_id, [sid for (sid,) in cambian])
    if afuera:
        pedidas = pedidas.filter(EtiquetaEnvio.shipping_id.not_in(afuera))
    updated = pedidas.update(
        {EtiquetaEnvio.logistica_id: payload.logistica_id},
        synchronize_session="fetch",
    )

    # PR8: the `marcar_stale` hook that used to live here is gone. The
    # `etiquetas_envio` triggers (ventas-ml-rediseno PR5) capture this same
    # write and enqueue the affected orders themselves, in this very
    # transaction -- an explicit call here would be a second, weaker copy
    # of that rule, and one that a new write path could silently forget.
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "actualizadas": updated,
        "salteadas": salteadas,
        "fuera_de_zona": [{"shipping_id": sid, "zona": zona} for sid, zona in sorted(afuera.items())],
        "logistica_id": payload.logistica_id,
        "logistica_nombre": logistica.nombre,
    }


@router.post(
    "/etiquetas-envio/asignar-masivo/conflictos",
    response_model=dict,
    summary="Cuántas etiquetas perdería otra logística en una asignación masiva",
)
def conflictos_asignar_masivo(
    payload: AsignarMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Cuenta las etiquetas del lote que ya tienen OTRA logística (ni vacía, ni
    'A designar', ni la misma que se va a asignar). Con más de cero, el panel
    pregunta si sobrescribir todas o cambiar solo las que no tienen logística.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")

    sobrescribiria = (
        db.query(EtiquetaEnvio)
        .filter(
            EtiquetaEnvio.shipping_id.in_(payload.shipping_ids),
            ~sin_logistica(ids_a_designar(db)),
            EtiquetaEnvio.logistica_id != payload.logistica_id,
        )
        .count()
    )
    return {"sobrescribiria": sobrescribiria}


@router.put(
    "/etiquetas-envio/fecha-masivo",
    response_model=dict,
    summary="Cambiar fecha de envío masivamente",
)
def cambiar_fecha_masivo(
    payload: CambiarFechaMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Reprograma la fecha de envío de un lote de etiquetas en una sola transacción.

    Usa el mismo permiso que el endpoint individual de cambio de fecha.
    """
    _check_permiso(db, current_user, "envios_flex.cambiar_fecha")

    updated = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
        .update(
            {EtiquetaEnvio.fecha_envio: payload.fecha_envio},
            synchronize_session="fetch",
        )
    )

    # PR8: the `marcar_stale` hook that used to live here is gone. The
    # `etiquetas_envio` triggers (ventas-ml-rediseno PR5) capture this same
    # write and enqueue the affected orders themselves, in this very
    # transaction -- an explicit call here would be a second, weaker copy
    # of that rule, and one that a new write path could silently forget.
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "actualizadas": updated,
        "fecha_envio": str(payload.fecha_envio),
    }


@router.put(
    "/etiquetas-envio/{shipping_id}/turbo",
    response_model=dict,
    summary="Marcar o desmarcar envío como turbo",
)
def toggle_turbo(
    shipping_id: str,
    es_turbo: bool = Query(..., description="True para marcar como turbo, False para desmarcar"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca o desmarca una etiqueta como turbo (mlshipping_method_id = '515282').

    Requiere permiso envios_flex.asignar_turbo.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_turbo")

    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    valor_anterior = etiqueta.es_turbo
    etiqueta.es_turbo = es_turbo
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "shipping_id": shipping_id,
        "es_turbo": es_turbo,
        "valor_anterior": valor_anterior,
    }


@router.put(
    "/etiquetas-envio/turbo-masivo",
    response_model=dict,
    summary="Marcar o desmarcar turbo en múltiples etiquetas",
)
def toggle_turbo_masivo(
    payload: ShippingIdsRequest,
    es_turbo: bool = Query(..., description="True para marcar como turbo, False para desmarcar"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca o desmarca múltiples etiquetas como turbo en una sola operación.

    Requiere permiso envios_flex.asignar_turbo.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_turbo")

    updated = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
        .update({EtiquetaEnvio.es_turbo: es_turbo}, synchronize_session="fetch")
    )
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "es_turbo": es_turbo,
        "actualizados": updated,
        "solicitados": len(payload.shipping_ids),
    }


@router.put(
    "/etiquetas-envio/{shipping_id}/lluvia",
    response_model=dict,
    summary="Marcar o desmarcar envío como lluvia",
)
def toggle_lluvia(
    shipping_id: str,
    es_lluvia: bool = Query(..., description="True para marcar como lluvia, False para desmarcar"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca o desmarca una etiqueta como lluvia (offset sobre costo turbo).

    Solo aplica cuando la etiqueta también es turbo.
    Requiere permiso envios_flex.asignar_lluvia.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_lluvia")

    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    valor_anterior = etiqueta.es_lluvia
    etiqueta.es_lluvia = es_lluvia
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "shipping_id": shipping_id,
        "es_lluvia": es_lluvia,
        "valor_anterior": valor_anterior,
    }


@router.put(
    "/etiquetas-envio/lluvia-masivo",
    response_model=dict,
    summary="Marcar o desmarcar lluvia en múltiples etiquetas",
)
def toggle_lluvia_masivo(
    payload: ShippingIdsRequest,
    es_lluvia: bool = Query(..., description="True para marcar como lluvia, False para desmarcar"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca o desmarca múltiples etiquetas como lluvia en una sola operación.

    Requiere permiso envios_flex.asignar_lluvia.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_lluvia")

    updated = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
        .update({EtiquetaEnvio.es_lluvia: es_lluvia}, synchronize_session="fetch")
    )
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "es_lluvia": es_lluvia,
        "actualizados": updated,
        "solicitados": len(payload.shipping_ids),
    }


# ── Flag de envío (mal pasado, cancelado, duplicado, otro) ───────


@router.put(
    "/etiquetas-envio/{shipping_id}/flag",
    response_model=dict,
    summary="Flaggear o desflaggear un envío",
)
def toggle_flag_envio(
    shipping_id: str,
    payload: FlagEnvioRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca un envío con un flag (mal_pasado, envio_cancelado, duplicado, otro)
    o lo quita (flag_envio=None).

    Los envíos flaggeados se muestran con badge visual en TabEnviosFlex
    y se contabilizan separados en las estadísticas.

    Requiere permiso envios_flex.config O seguimiento_envios.flag.
    """
    _check_any_permiso(db, current_user, ["envios_flex.config", "seguimiento_envios.flag"])

    if payload.flag_envio and payload.flag_envio not in FLAG_ENVIO_VALIDOS:
        raise HTTPException(
            422,
            f"Flag inválido. Valores permitidos: {', '.join(sorted(FLAG_ENVIO_VALIDOS))}",
        )

    sale_shipments.hold_sales(db, [shipping_id])
    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    valor_anterior = etiqueta.flag_envio

    if payload.flag_envio:
        etiqueta.flag_envio = payload.flag_envio
        etiqueta.flag_envio_motivo = payload.motivo
        etiqueta.flag_envio_at = datetime.now(UTC)
        etiqueta.flag_envio_usuario_id = current_user.id
    else:
        # Quitar flag
        etiqueta.flag_envio = None
        etiqueta.flag_envio_motivo = None
        etiqueta.flag_envio_at = None
        etiqueta.flag_envio_usuario_id = None

    ventas = (
        sale_shipments.note_flag(db, [shipping_id], payload.flag_envio, payload.motivo, current_user.id)
        if payload.flag_envio != valor_anterior
        else set()
    )
    db.commit()
    sale_shipments.publish(ventas)
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "shipping_id": shipping_id,
        "flag_envio": etiqueta.flag_envio,
        "valor_anterior": valor_anterior,
    }


@router.put(
    "/etiquetas-envio/flag-masivo",
    response_model=dict,
    summary="Flaggear o desflaggear múltiples envíos",
)
def toggle_flag_envio_masivo(
    payload: FlagEnvioMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca o desmarca múltiples etiquetas con un flag en una sola operación.

    Requiere permiso envios_flex.config O seguimiento_envios.flag.
    """
    _check_any_permiso(db, current_user, ["envios_flex.config", "seguimiento_envios.flag"])

    if payload.flag_envio and payload.flag_envio not in FLAG_ENVIO_VALIDOS:
        raise HTTPException(
            422,
            f"Flag inválido. Valores permitidos: {', '.join(sorted(FLAG_ENVIO_VALIDOS))}",
        )

    update_values: dict = {}
    if payload.flag_envio:
        update_values = {
            EtiquetaEnvio.flag_envio: payload.flag_envio,
            EtiquetaEnvio.flag_envio_motivo: payload.motivo,
            EtiquetaEnvio.flag_envio_at: datetime.now(UTC),
            EtiquetaEnvio.flag_envio_usuario_id: current_user.id,
        }
    else:
        update_values = {
            EtiquetaEnvio.flag_envio: None,
            EtiquetaEnvio.flag_envio_motivo: None,
            EtiquetaEnvio.flag_envio_at: None,
            EtiquetaEnvio.flag_envio_usuario_id: None,
        }

    sale_shipments.hold_sales(db, payload.shipping_ids)
    # Before the update: the sale's history says only what changed.
    changed = db.scalars(
        select(EtiquetaEnvio.shipping_id).where(
            EtiquetaEnvio.shipping_id.in_(payload.shipping_ids),
            EtiquetaEnvio.flag_envio.is_distinct_from(payload.flag_envio or None),
        )
    ).all()
    updated = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
        .update(update_values, synchronize_session="fetch")
    )
    ventas = sale_shipments.note_flag(db, changed, payload.flag_envio, payload.motivo, current_user.id)
    db.commit()
    sale_shipments.publish(ventas)
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "flag_envio": payload.flag_envio,
        "actualizados": updated,
        "solicitados": len(payload.shipping_ids),
    }


# ── Retornado (paquete devuelto a la oficina) ────────────────────


@router.put(
    "/etiquetas-envio/{shipping_id}/retornado",
    response_model=dict,
    summary="Marcar o desmarcar un envío como retornado",
)
def toggle_retornado(
    shipping_id: str,
    retornado: bool = True,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca un envío como retornado (paquete devuelto físicamente a la oficina)
    o lo desmarca. Independiente del sistema de flags.

    Requiere permiso envios_flex.config O seguimiento_envios.marcar_retornado.
    """
    _check_any_permiso(db, current_user, ["envios_flex.config", "seguimiento_envios.marcar_retornado"])

    # Before its label: «Canceladas en viaje» takes them in that order, and the other way round would block both.
    marks.take(db, [shipping_id])
    etiqueta = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id == shipping_id).first()
    if not etiqueta:
        raise HTTPException(404, f"Etiqueta {shipping_id} no encontrada")

    valor_anterior = etiqueta.retornado

    if retornado:
        etiqueta.retornado = True
        etiqueta.retornado_at = datetime.now(UTC)
        etiqueta.retornado_usuario_id = current_user.id
    else:
        etiqueta.retornado = None
        etiqueta.retornado_at = None
        etiqueta.retornado_usuario_id = None

    marks.from_shipments(db, [shipping_id], retornado, current_user.id)
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "shipping_id": shipping_id,
        "retornado": etiqueta.retornado,
        "valor_anterior": valor_anterior,
    }


@router.put(
    "/etiquetas-envio/retornado-masivo",
    response_model=dict,
    summary="Marcar o desmarcar múltiples envíos como retornados",
)
def toggle_retornado_masivo(
    payload: RetornadoMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Marca o desmarca múltiples etiquetas como retornadas en una sola operación.

    Requiere permiso envios_flex.config O seguimiento_envios.marcar_retornado.
    """
    _check_any_permiso(db, current_user, ["envios_flex.config", "seguimiento_envios.marcar_retornado"])

    if payload.retornado:
        update_values = {
            EtiquetaEnvio.retornado: True,
            EtiquetaEnvio.retornado_at: datetime.now(UTC),
            EtiquetaEnvio.retornado_usuario_id: current_user.id,
        }
    else:
        update_values = {
            EtiquetaEnvio.retornado: None,
            EtiquetaEnvio.retornado_at: None,
            EtiquetaEnvio.retornado_usuario_id: None,
        }

    marks.take(db, payload.shipping_ids)
    updated = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
        .update(update_values, synchronize_session="fetch")
    )
    marks.from_shipments(db, payload.shipping_ids, payload.retornado, current_user.id)
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "retornado": payload.retornado,
        "actualizados": updated,
        "solicitados": len(payload.shipping_ids),
    }


@router.put(
    "/etiquetas-envio/transporte-masivo",
    response_model=dict,
    summary="Asignar o quitar transporte a múltiples etiquetas",
)
def asignar_transporte_masivo(
    payload: AsignarTransporteMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """
    Asigna (o desasigna) el mismo transporte a un lote de etiquetas.

    Si transporte_id es None, desasigna el transporte de todas las
    etiquetas indicadas.  Requiere permiso envios_flex.asignar_logistica.
    """
    _check_permiso(db, current_user, "envios_flex.asignar_logistica")

    transporte_nombre: Optional[str] = None
    if payload.transporte_id is not None:
        transporte = (
            db.query(Transporte).filter(Transporte.id == payload.transporte_id, Transporte.activa.is_(True)).first()
        )
        if not transporte:
            raise HTTPException(404, "Transporte no encontrado o inactivo")
        transporte_nombre = transporte.nombre

    updated = (
        db.query(EtiquetaEnvio)
        .filter(EtiquetaEnvio.shipping_id.in_(payload.shipping_ids))
        .update(
            {EtiquetaEnvio.transporte_id: payload.transporte_id},
            synchronize_session="fetch",
        )
    )
    db.commit()
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})

    return {
        "ok": True,
        "actualizadas": updated,
        "transporte_id": payload.transporte_id,
        "transporte_nombre": transporte_nombre,
    }
