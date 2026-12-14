"""CRM D4a 2b (handoffs/crm-d4-plan.md §9, owner Rediseño L3): the items of a seller's day and their classes.

An item is an Anura call of any of the seller's internos (legajo → `rrhh_empleado_internos`) on that Buenos Aires day, or a WhatsApp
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
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.crm_clasificacion import CIERRES, LLAMADA, MAIL, NO_CORRESPONDIA, WHATSAPP, CrmClasificacion
from app.models.whatsapp import WhatsappChat
from app.services import crm_actividad as actividad
from app.services import crm_mail_conversaciones as mail
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.anura.llamadas import atendida


def _clase_de(clase: CrmClasificacion | None, cust_id: int | None = None) -> dict[str, Any]:
    return {"tipo": clase.tipo if clase else None, "cust_id": clase.cust_id if clase else cust_id}


def _item_llamada(llamada: AnuraLlamada, clase: CrmClasificacion | None) -> dict[str, Any]:
    contestada = atendida(llamada.estado, llamada.segundos_facturados, llamada.ultima_accion)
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


def _item_mail(conversacion: whatsapp.Conversacion, clase: CrmClasificacion | None) -> dict[str, Any]:
    """A customer's mail thread (mail-imap E6): `id` is its first received mail of the day (opens in CRM -> Mail);
    it takes no class: it is pending until the mailbox answers in the thread or someone closes it "Listo" (shared)."""
    estado = actividad.estado_chat(conversacion, clase.tipo if clase else None)
    return {
        "origen": "mail",
        "id": conversacion.mail_id,
        "hora": conversacion.primer_entrante,
        "contacto": conversacion.nombre,
        "direccion": None,
        "atendida": conversacion.tuvo_respuesta,
        "clasificable": False,
        "pendiente": estado.pendiente,
        "requiere_respuesta": estado.requiere_respuesta,
        "respondida": estado.respondida,
        "minutos_respuesta": estado.minutos_respuesta,
        "tipo": estado.tipo,
        "cust_id": conversacion.cust_id,
        "marcado_por": clase.clasificado_por if clase and estado.tipo in CIERRES else None,
        "marcado_at": clase.clasificado_at if clase and estado.tipo in CIERRES else None,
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
        # Who closed it and when (a mark is shared with the WhatsApp inbox: it may be someone else's).
        "marcado_por": clase.clasificado_por if clase and estado.tipo in CIERRES else None,
        "marcado_at": clase.clasificado_at if clase and estado.tipo in CIERRES else None,
    }


def _llamadas_del_dia(db: Session, usuario_id: int, fecha: date) -> list[AnuraLlamada]:
    propias = actividad.cuentas(db, [usuario_id]).get(usuario_id)
    if not propias:
        return []
    inicio, fin = actividad.limites(fecha, fecha)
    return list(
        db.scalars(
            select(AnuraLlamada)
            .where(actividad.CUENTA_DE_LA_LLAMADA.in_(propias), AnuraLlamada.fecha >= inicio, AnuraLlamada.fecha < fin)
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
    if chats:  # a chat closed from the WhatsApp inbox (anyone's mark) is closed here too
        clases += db.scalars(
            select(CrmClasificacion).where(
                CrmClasificacion.whatsapp_chat_id.in_([c.whatsapp_chat_id for c in chats]),
                CrmClasificacion.fecha == fecha,
                CrmClasificacion.tipo.in_(CIERRES),
            )
        )
    por_llamada = {c.anura_llamada_id: c for c in clases if c.origen == LLAMADA}
    por_chat = {c.whatsapp_chat_id: c for c in clases if c.origen == WHATSAPP}
    hilos = mail.conversaciones(db, [usuario_id], fecha, fecha)
    por_hilo = {
        c.mail_mensaje_id: c
        for c in (
            db.scalars(
                select(CrmClasificacion).where(
                    CrmClasificacion.mail_mensaje_id.in_([h.mail_id for h in hilos]), CrmClasificacion.fecha == fecha
                )
            )
            if hilos
            else []
        )
    }
    return {
        "fecha": fecha,
        "editable": actividad.editable(fecha),
        "items": [_item_llamada(x, por_llamada.get(x.id)) for x in llamadas]
        + [_item_chat(c, por_chat.get(c.whatsapp_chat_id)) for c in chats]
        + [_item_mail(c, por_hilo.get(c.mail_id)) for c in hilos],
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
    db: Session,
    usuario_id: int,
    fecha: date,
    origen: str,
    item_id: int,
    tipo: str | None,
    cust_id: int | None,
    *,
    actor: int | None = None,
) -> dict[str, Any]:
    """Set (or with `tipo` None, clear) the class of one of the user's own items of `fecha`. Someone else's item, or
    one of another day, is a 404 (it is not on this day of yours); an unanswered call, a class on an unanswered chat,
    `no_correspondia` on a call or on an answered chat, or a day outside the correction window is a 422. `actor` is who
    does it when it is not the seller (crm.ver_equipo acting on their Mi día): the mark stays the seller's and the
    audit names the actor."""
    actor = actor if actor is not None else usuario_id
    actividad.validar_correccion(fecha)
    if origen == LLAMADA and tipo in CIERRES:
        raise actividad.ActividadError(422, "Solo un chat sin responder se cierra")
    if origen == MAIL:
        return _cerrar_mail(db, usuario_id, fecha, item_id, tipo, actor=actor)
    if origen == LLAMADA:
        llamada = db.get(AnuraLlamada, item_id)
        propias = actividad.cuentas(db, [usuario_id]).get(usuario_id) or []
        if (
            llamada is None
            or (llamada.cuenta_atendio_id or llamada.cuenta_id) not in propias  # as CUENTA_DE_LA_LLAMADA
            or actividad.dia_de(llamada.fecha) != fecha
        ):
            raise _no_esta()
        if not atendida(llamada.estado, llamada.segundos_facturados, llamada.ultima_accion):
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
        if tipo in CIERRES and conversacion.tuvo_respuesta:
            raise actividad.ActividadError(422, "Solo un chat sin responder se cierra")
        if tipo is not None and tipo not in CIERRES and not conversacion.tuvo_respuesta:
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
            _auditar(db, actor, usuario_id, origen, item_id, fecha, clase.tipo, None)
            db.delete(clase)
            db.commit()
        return item(None)

    def nueva() -> CrmClasificacion:
        referencia = {"anura_llamada_id": item_id} if origen == LLAMADA else {"whatsapp_chat_id": item_id}
        return CrmClasificacion(usuario_id=usuario_id, fecha=fecha, origen=origen, tipo=tipo, **referencia)

    previa = buscar()
    antes = previa.tipo if previa is not None else None
    clase = _guardar(db, buscar, nueva)
    _auditar(db, actor, usuario_id, origen, item_id, fecha, antes, tipo)
    # The current owner of the item and its day; the audit keeps who classified it and when.
    clase.usuario_id, clase.fecha, clase.tipo, clase.cust_id = usuario_id, fecha, tipo, cust_id
    clase.clasificado_por, clase.clasificado_at = actor, datetime.now(UTC)
    db.commit()
    return item(clase)


def _cerrar_mail(
    db: Session, usuario_id: int, fecha: date, item_id: int, tipo: str | None, *, actor: int
) -> dict[str, Any]:
    """Close (or with None, reopen) an unanswered customer mail of the seller's day as "Listo": a mail takes no class
    and no "Contactado por mail". The close is the mail item's, shared by every seller of the mailbox. `actor` may be
    someone viewing that seller's day (crm.ver_equipo): the row is the seller's, the audit names the actor."""
    if tipo not in (None, NO_CORRESPONDIA):
        raise actividad.ActividadError(422, "Un mail solo se cierra como Listo (no requiere respuesta)")
    conversacion = next((c for c in mail.conversaciones(db, [usuario_id], fecha, fecha) if c.mail_id == item_id), None)
    if conversacion is None:
        raise _no_esta()
    if tipo is not None and conversacion.tuvo_respuesta:
        raise actividad.ActividadError(422, "Solo un mail sin responder se cierra")

    def buscar() -> CrmClasificacion | None:
        consulta = select(CrmClasificacion).where(
            CrmClasificacion.mail_mensaje_id == item_id, CrmClasificacion.fecha == fecha
        )
        return db.scalars(consulta).one_or_none()

    previa = buscar()
    antes = previa.tipo if previa is not None else None
    if tipo is None:
        if previa is not None:
            db.delete(previa)
    else:
        clase = _guardar(
            db,
            buscar,
            lambda: CrmClasificacion(
                usuario_id=usuario_id, fecha=fecha, origen=MAIL, tipo=tipo, mail_mensaje_id=item_id
            ),
        )
        clase.cust_id = conversacion.cust_id
        clase.clasificado_por, clase.clasificado_at = actor, datetime.now(UTC)
    if antes != tipo:
        db.add(
            Auditoria(
                **de_entidad(TipoAccion.MAIL_CIERRE, item_id),
                usuario_id=actor,
                tipo_accion=TipoAccion.MAIL_CIERRE,
                valores_anteriores={"tipo": antes, "fecha": fecha.isoformat()},
                valores_nuevos={
                    "tipo": tipo,
                    "fecha": fecha.isoformat(),
                    **({"vendedor_id": usuario_id} if actor != usuario_id else {}),
                },
            )
        )
    db.commit()
    return _item_mail(conversacion, buscar())


def _auditar(
    db: Session,
    actor: int,
    vendedor: int,
    origen: str,
    item_id: int,
    fecha: date,
    antes: str | None,
    despues: str | None,
) -> None:
    """A closing mark is always audited; a class only when someone else set it on the seller's Mi día."""
    por = vendedor if actor != vendedor else None
    if origen == WHATSAPP and {antes, despues} & set(CIERRES):
        auditar_cierre(db, actor, item_id, fecha, antes, despues, vendedor_id=por)
    elif por is not None and antes != despues:
        db.add(
            Auditoria(
                **de_entidad(TipoAccion.CRM_ITEM_CLASIFICADO_POR_OTRO, vendedor),
                usuario_id=actor,
                tipo_accion=TipoAccion.CRM_ITEM_CLASIFICADO_POR_OTRO,
                valores_anteriores={"tipo": antes, "fecha": fecha.isoformat(), "origen": origen, "item_id": item_id},
                valores_nuevos={"tipo": despues, "fecha": fecha.isoformat(), "origen": origen, "item_id": item_id},
            )
        )


def auditar_cierre(
    db: Session,
    quien: int,
    chat_id: int,
    fecha: date,
    antes: str | None,
    despues: str | None,
    *,
    vendedor_id: int | None = None,
) -> None:
    """One audit row per closing mark set, changed or undone (owner: who and when, also for Deshacer). `vendedor_id`
    names the seller whose Mi día it was set on, when `quien` is someone else."""
    if antes == despues or not ({antes, despues} & set(CIERRES)):
        return
    nuevos: dict[str, Any] = {"tipo": despues, "fecha": fecha.isoformat()}
    if vendedor_id is not None:
        nuevos["vendedor_id"] = vendedor_id
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_CHAT_CIERRE, chat_id),
            usuario_id=quien,
            tipo_accion=TipoAccion.WHATSAPP_CHAT_CIERRE,
            valores_anteriores={"tipo": antes, "fecha": fecha.isoformat()},
            valores_nuevos=nuevos,
        )
    )


def marcar_cierre(db: Session, chat: WhatsappChat, quien: int, tipo: str | None) -> CrmClasificacion | None:
    """The WhatsApp inbox's "Contactado por mail" / "Listo (no requiere respuesta)" (or, `tipo` None, Deshacer) on
    a chat the caller may read: the same mark Mi día sets, on the day of the customer's last message, so both screens
    show it. Only a chat whose last message is the customer's takes a mark (422); a class the seller already gave that
    day is never overwritten (409). Commits."""
    entrante, saliente = chat.last_inbound_at, chat.last_outbound_at
    fecha = actividad.dia_de(entrante) if entrante is not None else None
    clase = None
    if fecha is not None:
        consulta = select(CrmClasificacion).where(
            CrmClasificacion.whatsapp_chat_id == chat.id, CrmClasificacion.fecha == fecha
        )
        clase = db.scalars(consulta).one_or_none()
    if tipo is None:
        if clase is not None and clase.tipo in CIERRES:
            auditar_cierre(db, quien, chat.id, fecha, clase.tipo, None)
            db.delete(clase)
            db.commit()
        return None
    if entrante is None or (saliente is not None and saliente >= entrante):
        raise actividad.ActividadError(422, "Solo se cierra un chat sin responder")
    if clase is not None and clase.tipo not in CIERRES:
        raise actividad.ActividadError(409, "El chat ya tiene una clase de ese día en Mi día")
    antes = clase.tipo if clase is not None else None
    if clase is None:
        clase = _guardar(
            db,
            lambda: db.scalars(consulta).one_or_none(),
            lambda: CrmClasificacion(
                usuario_id=quien,
                fecha=fecha,
                origen=WHATSAPP,
                whatsapp_chat_id=chat.id,
                tipo=tipo,
                cust_id=chat.cust_id,
            ),
        )
    clase.tipo, clase.clasificado_por, clase.clasificado_at = tipo, quien, datetime.now(UTC)
    auditar_cierre(db, quien, chat.id, fecha, antes, tipo)
    db.commit()
    return clase
