"""CRM D4a 2b (handoffs/crm-d4-plan.md §9, owner Rediseño L3): the items of a seller's day and their classes.

An item is an Anura call of the seller's extension (legajo → `anura_cuenta_id`) on that Buenos Aires day, or a WhatsApp
conversation of the seller (one chat on one day, `crm_whatsapp_conversaciones`). An answered call and an answered
chat (or one only the seller wrote in) take a class; an unanswered chat stays pending until answered, or until the
seller marks it `no_correspondia` (owner L5: no answer was due, so it is left out of response time). The seller marks
their own items only, within the rolling correction window of `crm_actividad`. The day's counters are counted from these classes
there, never typed."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import LLAMADA, NO_CORRESPONDIA, WHATSAPP, CrmClasificacion
from app.services import crm_actividad as actividad
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.anura.llamadas import atendida


def _clase_de(clase: CrmClasificacion | None, cust_id: int | None = None) -> dict[str, Any]:
    return {"tipo": clase.tipo if clase else None, "cust_id": clase.cust_id if clase else cust_id}


def _item_llamada(llamada: AnuraLlamada, clase: CrmClasificacion | None) -> dict[str, Any]:
    contestada = atendida(llamada.estado, llamada.segundos_facturados)
    return {
        "origen": LLAMADA,
        "id": llamada.id,
        "hora": llamada.fecha,
        "contacto": llamada.numero_externo,
        "direccion": llamada.direccion,
        "atendida": contestada,
        "clasificable": contestada,
        "pendiente": contestada and clase is None,
        **_clase_de(clase),
    }


def _item_chat(conversacion: whatsapp.Conversacion, clase: CrmClasificacion | None) -> dict[str, Any]:
    """A conversation: `hora` is the customer's first message of the day, `atendida` says whether it got a reply (or
    only the seller wrote); only then it takes a class. The chat's linked customer is the default."""
    estado = actividad.estado_chat(conversacion, clase.tipo if clase else None)
    return {
        "origen": WHATSAPP,
        "id": conversacion.whatsapp_chat_id,
        "hora": conversacion.primer_entrante,
        "contacto": conversacion.nombre,
        "direccion": None,
        "atendida": conversacion.tuvo_respuesta,
        "clasificable": conversacion.tuvo_respuesta,
        "pendiente": estado.pendiente,
        "requiere_respuesta": estado.requiere_respuesta,
        "respondida": estado.respondida,
        "minutos_respuesta": estado.minutos_respuesta,
        "tipo": estado.tipo,
        "cust_id": clase.cust_id if clase else conversacion.cust_id,
    }


def _llamadas_del_dia(db: Session, usuario_id: int, fecha: date) -> list[AnuraLlamada]:
    cuenta = actividad.cuentas(db, [usuario_id]).get(usuario_id)
    if cuenta is None:
        return []
    inicio, fin = actividad.limites(fecha, fecha)
    return list(
        db.scalars(
            select(AnuraLlamada)
            .where(AnuraLlamada.cuenta_id == cuenta, AnuraLlamada.fecha >= inicio, AnuraLlamada.fecha < fin)
            .order_by(AnuraLlamada.fecha, AnuraLlamada.id)
        )
    )


def items(db: Session, usuario_id: int, fecha: date) -> dict[str, Any]:
    """The user's calls of `fecha` (oldest first), then their conversations, each with its class; `editable` says
    whether the day still takes classes. Without an extension there are no calls; without a line, no chats."""
    llamadas = _llamadas_del_dia(db, usuario_id, fecha)
    chats = whatsapp.conversaciones(db, [usuario_id], fecha, fecha)
    clases = list(
        db.scalars(
            select(CrmClasificacion).where(CrmClasificacion.usuario_id == usuario_id, CrmClasificacion.fecha == fecha)
        )
    )
    if llamadas:  # a call classified by the extension's previous owner still shows its class
        clases += db.scalars(
            select(CrmClasificacion).where(CrmClasificacion.anura_llamada_id.in_([x.id for x in llamadas]))
        )
    por_llamada = {c.anura_llamada_id: c for c in clases if c.origen == LLAMADA}
    por_chat = {c.whatsapp_chat_id: c for c in clases if c.origen == WHATSAPP}
    return {
        "fecha": fecha,
        "editable": actividad.editable(fecha),
        "items": [_item_llamada(x, por_llamada.get(x.id)) for x in llamadas]
        + [_item_chat(c, por_chat.get(c.whatsapp_chat_id)) for c in chats],
    }


def _no_esta() -> actividad.ActividadError:
    return actividad.ActividadError(404, "El ítem no está en tu día")


def _guardar(
    db: Session, buscar: Callable[[], CrmClasificacion | None], nueva: Callable[[], CrmClasificacion]
) -> CrmClasificacion:
    """The item's class row, inserted when missing; a double click that inserted it first is found instead."""
    clase = buscar()
    if clase is None:
        try:
            with db.begin_nested():  # only this insert rolls back if it loses the race
                clase = nueva()
                db.add(clase)
        except IntegrityError:
            clase = buscar()
    return clase


def clasificar(
    db: Session, usuario_id: int, fecha: date, origen: str, item_id: int, tipo: str | None, cust_id: int | None
) -> dict[str, Any]:
    """Set (or with `tipo` None, clear) the class of one of the user's own items of `fecha`. Someone else's item, or
    one of another day, is a 404 (it is not on this day of yours); an unanswered call, a class on an unanswered chat,
    `no_correspondia` on a call or on an answered chat, or a day outside the correction window is a 422."""
    actividad.validar_correccion(fecha)
    if origen == LLAMADA and tipo == NO_CORRESPONDIA:
        raise actividad.ActividadError(422, "Solo un chat sin responder se marca como que no correspondía responder")
    if origen == LLAMADA:
        llamada = db.get(AnuraLlamada, item_id)
        cuenta = actividad.cuentas(db, [usuario_id]).get(usuario_id)
        if llamada is None or cuenta is None or llamada.cuenta_id != cuenta or actividad.dia_de(llamada.fecha) != fecha:
            raise _no_esta()
        if not atendida(llamada.estado, llamada.segundos_facturados):
            raise actividad.ActividadError(422, "Solo se clasifican las llamadas atendidas")

        def buscar() -> CrmClasificacion | None:
            consulta = select(CrmClasificacion).where(CrmClasificacion.anura_llamada_id == item_id)
            return db.scalars(consulta).one_or_none()

        def item(clase: CrmClasificacion | None) -> dict[str, Any]:
            return _item_llamada(llamada, clase)

    else:
        conversacion = next(
            (c for c in whatsapp.conversaciones(db, [usuario_id], fecha, fecha) if c.whatsapp_chat_id == item_id), None
        )
        if conversacion is None:
            raise _no_esta()
        if tipo == NO_CORRESPONDIA and conversacion.tuvo_respuesta:
            raise actividad.ActividadError(
                422, "Solo un chat sin responder se marca como que no correspondía responder"
            )
        if tipo is not None and tipo != NO_CORRESPONDIA and not conversacion.tuvo_respuesta:
            raise actividad.ActividadError(422, "Solo se clasifican los chats respondidos")

        def buscar() -> CrmClasificacion | None:
            consulta = select(CrmClasificacion).where(
                CrmClasificacion.whatsapp_chat_id == item_id, CrmClasificacion.fecha == fecha
            )
            return db.scalars(consulta).one_or_none()

        def item(clase: CrmClasificacion | None) -> dict[str, Any]:
            return _item_chat(conversacion, clase)

        cust_id = cust_id if cust_id is not None else conversacion.cust_id  # the chat's linked customer by default

    if tipo is None:
        clase = buscar()
        if clase is not None:
            db.delete(clase)
            db.commit()
        return item(None)

    def nueva() -> CrmClasificacion:
        referencia = {"anura_llamada_id": item_id} if origen == LLAMADA else {"whatsapp_chat_id": item_id}
        return CrmClasificacion(usuario_id=usuario_id, fecha=fecha, origen=origen, tipo=tipo, **referencia)

    clase = _guardar(db, buscar, nueva)
    # The current owner of the item and its day; the audit keeps who classified it and when.
    clase.usuario_id, clase.fecha, clase.tipo, clase.cust_id = usuario_id, fecha, tipo, cust_id
    clase.clasificado_por, clase.clasificado_at = usuario_id, datetime.now(UTC)
    db.commit()
    return item(clase)
