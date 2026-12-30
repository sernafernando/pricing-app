"""CRM D4a 2b (handoffs/crm-d4-plan.md §9, owner Rediseño L3): the items of a seller's day and their classes.

An item is a real call (`crm_llamadas`: one each, whatever Anura's records) of any of the seller's internos (legajo → `rrhh_empleado_internos`) on that Buenos Aires day, or a WhatsApp
conversation of the seller (one chat on one day, `crm_whatsapp_conversaciones`). An answered call and an answered
chat (or one only the seller wrote in) take a class; an unanswered chat stays pending until answered, or until the
seller marks it `no_correspondia` (owner L5: no answer was due, so it is left out of response time). The seller marks
their own items only, within the rolling correction window of `crm_actividad`. The day's counters are counted from these classes
there, never typed."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Callable

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import SYSTEM_USERNAME
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.crm_clasificacion import CIERRES, LLAMADA, MAIL, NO_CORRESPONDIA, WHATSAPP, CrmClasificacion
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappChat, WhatsappMessage
from app.services import crm_actividad as actividad
from app.services import crm_llamadas
from app.services import crm_mail_conversaciones as mail
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.crm_llamadas import LlamadaDelDia


def fila_del_chat(
    db: Session, chat_id: int, fecha: date, *, cierre: bool, usuario_id: int | None = None
) -> CrmClasificacion | None:
    """The chat's closing mark of that day (`cierre`), or its class: it may have both, one row each. A chat lent that day
    may have a class of each seller: `usuario_id` says whose; without it, the first one (whether there is any)."""
    es_cierre = CrmClasificacion.tipo.in_(CIERRES)
    return db.scalars(
        select(CrmClasificacion)
        .where(
            CrmClasificacion.whatsapp_chat_id == chat_id,
            CrmClasificacion.fecha == fecha,
            es_cierre if cierre else ~es_cierre,
            *([CrmClasificacion.usuario_id == usuario_id] if usuario_id is not None else []),
        )
        .order_by(CrmClasificacion.id)
    ).first()


def _clase_de(clase: CrmClasificacion | None, cust_id: int | None = None) -> dict[str, Any]:
    return {"tipo": clase.tipo if clase else None, "cust_id": clase.cust_id if clase else cust_id}


def _item_llamada(llamada: LlamadaDelDia, clase: CrmClasificacion | None) -> dict[str, Any]:
    return {
        "origen": LLAMADA,
        "id": llamada.id,
        "hora": llamada.fecha,
        "contacto": llamada.numero,
        "direccion": llamada.direccion,
        "atendida": llamada.atendida,
        "clasificable": llamada.atendida,
        "pendiente": llamada.atendida and clase is None,
        "suma": llamada.suma,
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


def _item_chat(
    conversacion: whatsapp.Conversacion, clase: CrmClasificacion | None, sistema: int | None
) -> dict[str, Any]:
    """A conversation: `hora` is the customer's first message of the day, `atendida` says whether it got a reply (or
    only the seller wrote); only then it takes a class. The chat's linked customer is the default. `sistema`: the
    system user's id."""
    estado = actividad.estado_chat(conversacion, clase.tipo if clase else None)
    cerrado = clase is not None and estado.tipo in CIERRES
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
        # Who closed it and when (a mark is shared with the WhatsApp inbox: it may be someone else's, or the system's).
        "marcado_por": clase.clasificado_por if cerrado else None,
        "marcado_at": clase.clasificado_at if cerrado else None,
        "closed_by_system": cerrado and sistema is not None and clase.clasificado_por == sistema,
    }


def _sistema(db: Session) -> int | None:
    return db.scalar(select(Usuario.id).where(Usuario.username == SYSTEM_USERNAME))


def _llamadas_del_dia(db: Session, usuario_id: int, fecha: date) -> list[LlamadaDelDia]:
    propias = actividad.cuentas(db, [usuario_id]).get(usuario_id)
    if not propias:
        return []
    return [x for llamada in crm_llamadas.leer(db, *actividad.limites(fecha, fecha)) for x in llamada.items(propias)]


def items(db: Session, usuario_id: int, fecha: date) -> dict[str, Any]:
    """The user's calls of `fecha` (oldest first), then their conversations, each with its class; `editable` says
    whether the day still takes classes. Without an extension there are no calls; without a line, no chats."""
    llamadas = _llamadas_del_dia(db, usuario_id, fecha)
    chats = whatsapp.conversaciones(db, [usuario_id], fecha, fecha)
    # The seller's own class of each chat, and its mark whoever set it (it may come from the WhatsApp inbox).
    clases: dict[int, CrmClasificacion] = {}
    cierres: dict[int, CrmClasificacion] = {}
    de = {c.whatsapp_chat_id: c for c in chats}
    if chats:
        for fila in db.scalars(
            select(CrmClasificacion).where(
                CrmClasificacion.whatsapp_chat_id.in_([c.whatsapp_chat_id for c in chats]),
                or_(
                    and_(CrmClasificacion.fecha == fecha, CrmClasificacion.usuario_id == usuario_id),
                    and_(
                        CrmClasificacion.tipo.in_(CIERRES),
                        CrmClasificacion.fecha.in_({fecha} | {c.fecha_cierre for c in chats}),
                    ),
                ),
            )
        ):
            if fila.tipo not in CIERRES:
                clases[fila.whatsapp_chat_id] = fila
            elif de[fila.whatsapp_chat_id].fecha_cierre == fila.fecha and de[fila.whatsapp_chat_id].vale_cierre(
                fila.clasificado_at
            ):
                cierres[fila.whatsapp_chat_id] = fila
    sistema = _sistema(db) if chats else None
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
        "items": [_item_llamada(x, x.clase) for x in llamadas]
        + [
            _item_chat(
                c, actividad.la_que_vale(c, clases.get(c.whatsapp_chat_id), cierres.get(c.whatsapp_chat_id)), sistema
            )
            for c in chats
        ]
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


def _tomar_chat(db: Session, chat_id: int) -> WhatsappChat:
    """The chat, fresh and held until the commit. Whoever writes its class or its mark takes it before looking for the
    row, so the inbox and Mi día go one after the other; storing a message updates the chat first, so it waits too, or
    is waited for. `key_share`: rows that only point to the chat (a send, a label) are not held up."""
    return db.scalars(
        select(WhatsappChat)
        .where(WhatsappChat.id == chat_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).one()


def _ultimo_del_cliente(db: Session, chat_id: int) -> int:
    ultimo = select(func.max(WhatsappMessage.id)).where(
        WhatsappMessage.chat_id == chat_id, WhatsappMessage.from_me.is_(False)
    )
    return db.scalar(ultimo) or 0


def _rechazar_si_llego_otro(db: Session, chat_id: int, fecha: date, ultimo_visto: int) -> None:
    """A mark never closes a customer message nobody saw: one stored after `ultimo_visto`, unless it is old history
    loaded later (409)."""
    if db.scalar(
        select(WhatsappMessage.id)
        .where(
            WhatsappMessage.chat_id == chat_id,
            WhatsappMessage.id > ultimo_visto,
            WhatsappMessage.from_me.is_(False),
            WhatsappMessage.ts >= actividad.limites(fecha, fecha)[0],
        )
        .limit(1)
    ):
        raise actividad.ActividadError(409, "Llegó un mensaje nuevo del cliente: miralo antes de marcar el chat")


def _ahora_de_la_base(db: Session) -> datetime:
    """The clock that stamps the stored messages the mark is compared with (the tests' SQLite has none)."""
    if db.get_bind().dialect.name != "postgresql":
        return datetime.now(UTC)
    return db.scalar(select(func.clock_timestamp()))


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
    `no_correspondia` on a call or on an answered chat, or a day outside the correction window is a 422; closing a chat
    while a message of the customer is being stored is a 409 (nobody saw it). `actor` is who
    does it when it is not the seller (crm.ver_equipo acting on their Mi día): the mark stays the seller's and the
    audit names the actor."""
    actor = actor if actor is not None else usuario_id
    actividad.validar_correccion(fecha)
    if origen == LLAMADA and tipo in CIERRES:
        raise actividad.ActividadError(422, "Solo un chat sin responder se cierra")
    if origen == MAIL:
        return _cerrar_mail(db, usuario_id, fecha, item_id, tipo, actor=actor)
    dia = fecha  # the row's
    if origen == LLAMADA:
        llamada = next((x for x in _llamadas_del_dia(db, usuario_id, fecha) if x.id == item_id), None)
        if llamada is None:
            raise _no_esta()
        if not llamada.atendida:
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
        dia = fecha if conversacion.tuvo_respuesta else conversacion.fecha_cierre
        if tipo in CIERRES and conversacion.tuvo_respuesta:
            raise actividad.ActividadError(422, "Solo un chat sin responder se cierra")
        if tipo is not None and tipo not in CIERRES and not conversacion.tuvo_respuesta:
            raise actividad.ActividadError(422, "Solo se clasifican los chats respondidos")

        def buscar() -> CrmClasificacion | None:
            # An unanswered chat takes the mark, an answered one the class: the other row is never touched.
            if conversacion.tuvo_respuesta:
                return fila_del_chat(db, item_id, fecha, cierre=False, usuario_id=usuario_id)
            return fila_del_chat(db, item_id, dia, cierre=True)

        def item(clase: CrmClasificacion | None) -> dict[str, Any]:
            if clase is None and not conversacion.tuvo_respuesta:  # the mark is off: it shows its class, if any
                clase = fila_del_chat(db, item_id, fecha, cierre=False, usuario_id=usuario_id)
            return _item_chat(conversacion, clase, sistema)

        sistema = _sistema(db)
        cust_id = cust_id if cust_id is not None else conversacion.cust_id  # the chat's linked customer by default
        antes_de_tomarlo = _ultimo_del_cliente(db, item_id)
        _tomar_chat(db, item_id)
        if conversacion.prestamo_terminado and not conversacion.tuvo_respuesta and buscar() is not None:
            raise actividad.ActividadError(422, "El préstamo de este chat ya terminó: su cierre no se puede cambiar")
        if tipo in CIERRES:  # a message that was being stored at this very moment
            _rechazar_si_llego_otro(db, item_id, fecha, antes_de_tomarlo)

    if tipo is None:
        clase = buscar()
        if clase is not None:
            _auditar(db, actor, usuario_id, origen, item_id, dia, clase.tipo, None)
            db.delete(clase)
            db.commit()
        return item(None)

    def nueva() -> CrmClasificacion:
        referencia = {"anura_llamada_id": item_id} if origen == LLAMADA else {"whatsapp_chat_id": item_id}
        return CrmClasificacion(usuario_id=usuario_id, fecha=dia, origen=origen, tipo=tipo, **referencia)

    previa = buscar()
    antes = previa.tipo if previa is not None else None
    clase = _guardar(db, buscar, nueva)
    _auditar(db, actor, usuario_id, origen, item_id, dia, antes, tipo)
    # The current owner of the item and its day; the audit keeps who classified it and when.
    clase.usuario_id, clase.fecha, clase.tipo, clase.cust_id = usuario_id, dia, tipo, cust_id
    clase.clasificado_por, clase.clasificado_at = actor, _ahora_de_la_base(db)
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


def marcar_cierre(
    db: Session, chat: WhatsappChat, quien: int, tipo: str | None, *, ultimo_visto: int | None = None
) -> CrmClasificacion | None:
    """The WhatsApp inbox's "Contactado por mail" / "Listo (no requiere respuesta)" (or, `tipo` None, Deshacer) on
    a chat the caller may read: the same mark Mi día sets, on the day of the customer's last message, so both screens
    show it. Any chat takes it, also when we wrote last (owner 30/12: "que esté siempre disponible"): Mi día ignores
    the mark of an answered conversation (`estado_chat`). A chat the customer never wrote in has no such day: its mark
    goes on the day before we knew the chat, which has no conversation for Mi día to read as closed. `ultimo_visto`:
    the last message the caller's screen showed; a newer one from the customer refuses the mark (409). A class the
    seller gave that day is another row: the mark neither changes nor needs it. The chat's row is locked first: a
    message being stored right now is waited for and seen, and one that comes next is stored after the mark and
    reopens the chat. Commits."""
    chat = _tomar_chat(db, chat.id)
    if chat.last_inbound_at is not None:
        fecha = actividad.dia_de(chat.last_inbound_at)
    else:
        fecha = actividad.dia_de(chat.created_at) - timedelta(days=1)

    def buscar() -> CrmClasificacion | None:
        return fila_del_chat(db, chat.id, fecha, cierre=True)

    clase = buscar()
    if tipo is None:
        if clase is not None:
            auditar_cierre(db, quien, chat.id, fecha, clase.tipo, None)
            db.delete(clase)
            db.commit()
        return None
    if ultimo_visto is not None:
        _rechazar_si_llego_otro(db, chat.id, fecha, ultimo_visto)
    antes = clase.tipo if clase is not None else None
    if clase is None:
        clase = _guardar(
            db,
            buscar,
            lambda: CrmClasificacion(
                usuario_id=quien,
                fecha=fecha,
                origen=WHATSAPP,
                whatsapp_chat_id=chat.id,
                tipo=tipo,
                cust_id=chat.cust_id,
            ),
        )
    clase.tipo, clase.clasificado_por, clase.clasificado_at = tipo, quien, _ahora_de_la_base(db)
    auditar_cierre(db, quien, chat.id, fecha, antes, tipo)
    db.commit()
    return clase
