"""Marks a chat "Listo (no requiere respuesta)" by itself when the customer only closed the conversation (owner 30/12).

After a message is stored: when we had answered, our last messages asked and promised nothing and everything the
customer wrote since is a closing (`closing.is_closing`), the chat takes the mark Mi día and the inbox share, set by the user
"sistema". Whatever they write later reopens the chat, by the inbox's own rule, and a message that is not a closing also
removes the mark (it may have been written before it).

What a person did wins: a class of that day or a mark of theirs still standing is never touched, and after someone
undoes the system's mark it is not set again until we write. A mark of theirs the customer already reopened gives way.
Runs after the message's commit, in its own transaction: a failure is logged (its type only) and the message stays
stored."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Optional

from sqlalchemy import exists, func, not_, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.constants import get_system_user_id
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.crm_clasificacion import NO_CORRESPONDIA, WHATSAPP, CrmClasificacion
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage
from app.services import crm_actividad as actividad
from app.services.crm_clasificaciones import _ahora_de_la_base, _tomar_chat, auditar_cierre, fila_del_chat
from app.services.whatsapp.closing import is_closing, leaves_pending
from app.services.whatsapp.live import Changes
from app.services.whatsapp_accesos import oculto_familiar
from app.services.whatsapp_bandeja import _cierre_vigente, desde_chats
from app.services.whatsapp_vinculos import columnas_estado

logger = logging.getLogger(__name__)

# The poll also brings old messages (a line linked today): those are not marked.
MAX_AGE = timedelta(hours=24)
# More than this from one side in a row is not a "gracias": it is not marked.
MAX_MESSAGES = 20

C, K, M = WhatsappChat, CrmClasificacion, WhatsappMessage


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def review(db: Session, changes: Changes, *, edited: bool = False, now: Optional[datetime] = None) -> None:
    """Set, move or remove the system's mark on each chat with a new message; with `edited`, also on a chat whose
    message changed its text, which can only lose the mark. Call it after the commit and before telling the open
    inboxes. Never raises."""
    now = now or datetime.now(UTC)
    new = {chat_id: any(messages.values()) for chat_id, messages in changes.by_chat.items()}
    try:
        chat_ids = _waiting(db, [chat_id for chat_id, is_new in new.items() if is_new or edited], now)
    except Exception as error:  # noqa: BLE001 - see `_failed`
        return _failed(db, "chats not read", error)
    for chat_id in chat_ids:
        # Twice: a message edited into a question reopens nothing by itself, and the poll does not see edits.
        for _attempt in range(2):
            try:
                _review_chat(db, chat_id, new[chat_id])
                db.commit()
                break
            except Exception as error:  # noqa: BLE001 - see `_failed`
                _failed(db, f"chat {chat_id} not reviewed", error)


def _failed(db: Session, what: str, error: Exception) -> None:
    """The message is stored already: nothing here may reach the caller, nor the customer's text the log."""
    db.rollback()
    logger.warning("whatsapp auto done: %s (%s)", what, type(error).__name__)


def _waiting(db: Session, chat_ids: list[int], now: datetime) -> list[int]:
    """Those whose last message is the customer's, and recent: one query, so loading a line's history costs nothing."""
    if not chat_ids:
        return []
    return list(
        db.scalars(
            select(C.id)
            .where(C.id.in_(chat_ids), C.last_inbound_at > C.last_outbound_at, C.last_inbound_at >= now - MAX_AGE)
            .order_by(C.id)
        )
    )


def _review_chat(db: Session, chat_id: int, new: bool) -> None:
    # Locked: storing a message of this chat updates its row, so none slips in between the reading and the mark.
    chat = _tomar_chat(db, chat_id)
    if chat.last_inbound_at is None or chat.last_outbound_at is None:
        return
    inbound, outbound = _utc(chat.last_inbound_at), _utc(chat.last_outbound_at)
    if outbound >= inbound:  # we answered since `_waiting` read it
        return
    day = actividad.dia_de(inbound)
    # A chat may have both that day, one row each: only the mark is ever touched here.
    mark = fila_del_chat(db, chat_id, day, cierre=True)
    has_class = fila_del_chat(db, chat_id, day, cierre=False) is not None
    if mark is None and (has_class or not new):
        return
    system = get_system_user_id(db)
    by_system = mark is not None and mark.clasificado_por == system
    if mark is not None and not by_system and _stands(db, chat_id):
        return
    if not _only_closed(db, chat):
        if by_system:
            auditar_cierre(db, system, chat_id, day, mark.tipo, None)
            db.delete(mark)
        return
    if has_class:
        return
    if not by_system:
        if not new or not _markable(db, chat_id) or _undone_by_a_person(db, chat_id, system, outbound):
            return
        if mark is None:
            mark = K(fecha=day, origen=WHATSAPP, whatsapp_chat_id=chat_id)
            db.add(mark)
        # From no mark: a person's one, audited when they set it, had already fallen.
        auditar_cierre(db, system, chat_id, day, None, NO_CORRESPONDIA)
    mark.usuario_id = mark.clasificado_por = system
    mark.tipo, mark.cust_id = NO_CORRESPONDIA, chat.cust_id
    mark.clasificado_at = _applied_at(db, chat)


def _stands(db: Session, chat_id: int) -> bool:
    return db.scalar(select(C.id).where(C.id == chat_id, exists(_cierre_vigente()))) is not None


def _applied_at(db: Session, chat: WhatsappChat) -> datetime:
    """When it is set, by the database's clock, the one that stamps the stored messages; never before the messages it
    closes. One written or stored after the mark reopens the chat."""
    stored = db.scalar(select(func.max(M.created_at)).where(M.chat_id == chat.id, M.ts >= chat.last_outbound_at))
    return max(_utc(t) for t in (_ahora_de_la_base(db), chat.last_inbound_at, stored) if t is not None)


def _by_another_line(chat: WhatsappChat):
    """A send of this chat by another line, since the last message of ours the chat itself holds."""
    E, sent = WhatsappEnvio, aliased(WhatsappMessage)
    own = select(func.max(M.ts)).where(M.chat_id == chat.id, M.from_me.is_(True)).scalar_subquery()
    return (
        select(E.id)
        .outerjoin(sent, sent.id == E.mensaje_id)
        .where(
            E.chat_id == chat.id,
            E.via_phone_id.is_not(None),
            E.estado == "enviado",
            or_(own.is_(None), func.coalesce(sent.ts, E.created_at) >= own),
        )
        .limit(1)
    )


def _only_closed(db: Session, chat: WhatsappChat) -> bool:
    """Everything the customer wrote since our last message is a closing, and what we wrote before asked and
    promised nothing. Never when our last answer left by another line (a lent chat): it is not among these messages."""
    if db.scalar(_by_another_line(chat)) is not None:
        return False
    theirs = db.scalars(
        select(M)
        .where(M.chat_id == chat.id, M.from_me.is_(False), M.ts >= chat.last_outbound_at)
        .limit(MAX_MESSAGES + 1)
    ).all()
    if not theirs or len(theirs) > MAX_MESSAGES or not all(is_closing(m) for m in theirs):
        return False
    before = db.scalar(
        select(M.ts)
        .where(M.chat_id == chat.id, M.from_me.is_(False), M.ts < chat.last_outbound_at)
        .order_by(M.ts.desc())
        .limit(1)
    )
    ours = select(M.kind, M.body, M.media_mimetype).where(
        M.chat_id == chat.id, M.from_me.is_(True), M.ts <= chat.last_outbound_at
    )
    if before is not None:
        ours = ours.where(M.ts >= before)
    return not any(leaves_pending(m) for m in db.execute(ours.order_by(M.ts.desc()).limit(MAX_MESSAGES)))


def _markable(db: Session, chat_id: int) -> bool:
    """An inbox chat that can be "sin responder": never a group, an interno, a discarded or a familiar one."""
    state = columnas_estado()[0]
    query = desde_chats(con_ultimo=False)(select(C.id)).where(
        C.id == chat_id, state.notin_(("interno", "no_cliente")), not_(oculto_familiar(None))
    )
    return db.scalar(query) is not None


def _undone_by_a_person(db: Session, chat_id: int, system: int, since: datetime) -> bool:
    """Whether a person took a mark off this chat after our last message (`since`)."""
    kind = TipoAccion.WHATSAPP_CHAT_CIERRE
    entity = de_entidad(kind, chat_id)
    undone = db.scalars(
        select(Auditoria.valores_nuevos).where(
            Auditoria.entidad_tipo == entity["entidad_tipo"],
            Auditoria.entidad_id == chat_id,
            Auditoria.tipo_accion == kind,
            Auditoria.usuario_id != system,
            Auditoria.fecha >= since.replace(tzinfo=None),  # stored in UTC, without a zone
        )
    )
    return any((values or {}).get("tipo") is None for values in undone)
