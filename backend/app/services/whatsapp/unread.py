"""Unread WhatsApp messages per Pricing user (owner 23/12: "Dale"). It never calls WAHA: the customer gets no read
receipt from it. Who may read a chat is checked by the callers (`whatsapp_bandeja`: the list's rows are already within
`visible()`, and the router checks `chat_legible` before a write)."""

from __future__ import annotations

from typing import Dict, Sequence, Tuple

from sqlalchemy import case, false, func, literal, or_, select, true, union_all
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models.whatsapp import WhatsappMessage
from app.models.whatsapp_unread import WhatsappChatRead, WhatsappUnreadStart

MAX_UNREAD = 100  # shown as "99+": a long-ignored chat is not counted to the end


def _insert(db: Session, model):
    return (postgresql if db.get_bind().dialect.name == "postgresql" else sqlite).insert(model)


def ensure_start(db: Session, user_id: int) -> None:
    """The user's count starts now, at 0, unless it started already."""
    if db.get(WhatsappUnreadStart, user_id) is not None:
        return
    db.execute(_insert(db, WhatsappUnreadStart).values(user_id=user_id).on_conflict_do_nothing())
    db.commit()


def counts(db: Session, user_id: int, chat_ids: Sequence[int]) -> Dict[int, Tuple[int, bool]]:
    """`{chat_id: (unread, marked by hand)}` for the chats that have either; the number stops at `MAX_UNREAD`.
    Unread: the customer's messages stored after the last one the user saw, not deleted, and written since their
    start, so an old line's history loaded later does not count."""
    if not chat_ids:
        return {}
    marks = {
        r.chat_id: r
        for r in db.execute(
            select(
                WhatsappChatRead.chat_id, WhatsappChatRead.last_read_message_id, WhatsappChatRead.marked_unread
            ).where(WhatsappChatRead.user_id == user_id, WhatsappChatRead.chat_id.in_(chat_ids))
        )
    }
    unread: Dict[int, int] = {}
    started_at = db.scalar(select(WhatsappUnreadStart.started_at).where(WhatsappUnreadStart.user_id == user_id))
    if started_at is not None:
        m = WhatsappMessage

        def capped(chat_id: int):
            last = marks[chat_id].last_read_message_id if chat_id in marks else 0
            unseen = (
                select(m.id)
                .where(m.chat_id == chat_id, m.id > last, m.ts >= started_at)
                .where(m.from_me.is_(False), m.revoked_at.is_(None))
                .limit(MAX_UNREAD)
                .subquery()
            )
            return select(literal(chat_id), func.count()).select_from(unseen)

        # One limited count per chat (a page has at most 100): the database stops at the limit too.
        unread = {chat_id: n for chat_id, n in db.execute(union_all(*map(capped, chat_ids))) if n}
    return {
        c: (unread.get(c, 0), bool(c in marks and marks[c].marked_unread))
        for c in chat_ids
        if c in unread or c in marks
    }


def mark_read(db: Session, user_id: int, chat_id: int, message_id: int) -> bool:
    """The user saw the chat up to `message_id`. It never goes back, and never past what is stored (a message still to
    come must count). True when something changed."""
    m, t = WhatsappMessage, WhatsappChatRead
    seen = db.scalar(select(func.max(m.id)).where(m.chat_id == chat_id, m.id <= message_id)) or 0
    stmt = _insert(db, t).values(user_id=user_id, chat_id=chat_id, last_read_message_id=seen, marked_unread=False)
    new = stmt.excluded.last_read_message_id
    return _upsert(
        db,
        stmt.on_conflict_do_update(
            index_elements=[t.user_id, t.chat_id],
            set_={
                "last_read_message_id": case((new > t.last_read_message_id, new), else_=t.last_read_message_id),
                "marked_unread": false(),
                "updated_at": func.now(),
            },
            where=or_(new > t.last_read_message_id, t.marked_unread.is_(True)),
        ),
    )


def mark_unread(db: Session, user_id: int, chat_id: int) -> bool:
    """Marked as unread by hand ("Marcar como no leído"): the mark stays until the user sees the chat again. True when something changed."""
    t = WhatsappChatRead
    stmt = _insert(db, t).values(user_id=user_id, chat_id=chat_id, marked_unread=True)
    return _upsert(
        db,
        stmt.on_conflict_do_update(
            index_elements=[t.user_id, t.chat_id],
            set_={"marked_unread": true(), "updated_at": func.now()},
            where=t.marked_unread.is_(False),
        ),
    )


def _upsert(db: Session, stmt) -> bool:
    changed = db.execute(stmt.returning(WhatsappChatRead.chat_id)).first() is not None
    db.commit()
    return changed
