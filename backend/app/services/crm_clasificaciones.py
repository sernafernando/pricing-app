"""CRM D4a 2b (handoffs/crm-d4-plan.md §9, owner Rediseño L3): the items of a seller's day and their classes.

An item is an Anura call of the seller's extension (legajo → `anura_cuenta_id`) on that Buenos Aires day. Only an
answered call takes a class; the seller classifies their own items only, within the rolling correction window of
`crm_actividad`. The day's counters are counted from these classes there, never typed."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import LLAMADA, CrmClasificacion
from app.services import crm_actividad as actividad
from app.services.anura.llamadas import atendida


def _item(llamada: AnuraLlamada, clase: CrmClasificacion | None) -> dict[str, Any]:
    contestada = atendida(llamada.estado, llamada.segundos_facturados)
    return {
        "origen": LLAMADA,
        "id": llamada.id,
        "hora": llamada.fecha,
        "contacto": llamada.numero_externo,
        "direccion": llamada.direccion,
        "atendida": contestada,
        "clasificable": contestada,
        "tipo": clase.tipo if clase else None,
        "cust_id": clase.cust_id if clase else None,
    }


def items(db: Session, usuario_id: int, fecha: date) -> dict[str, Any]:
    """The user's calls of `fecha`, oldest first, each with its class; `editable` says whether the day still takes
    classes. A user without an extension has no items."""
    cuenta = actividad.cuentas(db, [usuario_id]).get(usuario_id)
    llamadas: list[AnuraLlamada] = []
    if cuenta is not None:
        inicio, fin = actividad.limites(fecha, fecha)
        llamadas = list(
            db.scalars(
                select(AnuraLlamada)
                .where(AnuraLlamada.cuenta_id == cuenta, AnuraLlamada.fecha >= inicio, AnuraLlamada.fecha < fin)
                .order_by(AnuraLlamada.fecha, AnuraLlamada.id)
            )
        )
    clases = {}
    if llamadas:
        consulta = select(CrmClasificacion).where(CrmClasificacion.anura_llamada_id.in_([x.id for x in llamadas]))
        clases = {c.anura_llamada_id: c for c in db.scalars(consulta)}
    return {
        "fecha": fecha,
        "editable": actividad.editable(fecha),
        "items": [_item(x, clases.get(x.id)) for x in llamadas],
    }


def _clase(db: Session, llamada_id: int) -> CrmClasificacion | None:
    return db.scalars(select(CrmClasificacion).where(CrmClasificacion.anura_llamada_id == llamada_id)).one_or_none()


def clasificar(
    db: Session, usuario_id: int, fecha: date, origen: str, item_id: int, tipo: str | None, cust_id: int | None
) -> dict[str, Any]:
    """Set (or with `tipo` None, clear) the class of one of the user's own items of `fecha`. Someone else's item, or
    one of another day, is a 404 (it is not on this day of yours); an unanswered call or a day outside the correction
    window is a 422."""
    actividad.validar_correccion(fecha)
    cuenta = actividad.cuentas(db, [usuario_id]).get(usuario_id)
    llamada = db.get(AnuraLlamada, item_id) if origen == LLAMADA else None
    if llamada is None or cuenta is None or llamada.cuenta_id != cuenta or actividad.dia_de(llamada.fecha) != fecha:
        raise actividad.ActividadError(404, "El ítem no está en tu día")
    if not atendida(llamada.estado, llamada.segundos_facturados):
        raise actividad.ActividadError(422, "Solo se clasifican las llamadas atendidas")

    clase = _clase(db, llamada.id)
    if tipo is None:
        if clase is not None:
            db.delete(clase)
            db.commit()
        return _item(llamada, None)
    if clase is None:
        try:
            with db.begin_nested():  # only this insert rolls back if a double click inserted the item first
                clase = CrmClasificacion(
                    usuario_id=usuario_id, fecha=fecha, origen=LLAMADA, anura_llamada_id=llamada.id, tipo=tipo
                )
                db.add(clase)
        except IntegrityError:
            clase = _clase(db, llamada.id)
    # The current owner of the extension and the call's day; the audit keeps who classified it and when.
    clase.usuario_id, clase.fecha, clase.tipo, clase.cust_id = usuario_id, fecha, tipo, cust_id
    clase.clasificado_por, clase.clasificado_at = usuario_id, datetime.now(UTC)
    db.commit()
    return _item(llamada, clase)
