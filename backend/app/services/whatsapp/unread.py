"""Unread WhatsApp messages per Pricing user (owner 23/12: "Dale"). It never calls WAHA: the customer gets no read
receipt from it. Who may read a chat is checked by the callers (`whatsapp_bandeja`: the list's rows are already within
`visible()`, and the router checks `chat_legible` before a write)."""

from __future__ import annotations

from typing import Dict, Sequence, Tuple

from sqlalchemy import and_, case, exists, false, func, or_, select, true
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models.whatsapp import WhatsappChat, WhatsappMessage
from app.models.whatsapp_unread import WhatsappChatRead, WhatsappUnreadStart

MAX_UNREAD = 100  # shown as "99+": a long-ignored chat is not counted to the end


def _insert(db: Session, model):
    return (postgresql if db.get_bind().dialect.name == "postgresql" else sqlite).insert(model)


def ensure_start(db: Session, user_id: int) -> None:
    """The user's count starts now, at 0, unless it started already."""
    if db.get(WhatsappUnreadStart, user_id) is not None:
        return
    newest = select(func.coalesce(func.max(WhatsappMessage.id), 0)).scalar_subquery()
    db.execute(
        _insert(db, WhatsappUnreadStart).values(user_id=user_id, start_message_id=newest).on_conflict_do_nothing()
    )
    db.commit()


def counts(db: Session, user_id: int, chat_ids: Sequence[int]) -> Dict[int, Tuple[int, bool]]:
    """`{chat_id: (unread, marked by hand)}` for the chats that have either; the number stops at `MAX_UNREAD`.
    Unread: the customer's messages stored after the last one the user saw, not deleted, and written since their
    start, so an old line's history loaded later does not count."""
    if not chat_ids:
        return {}
    c, m, r, start = WhatsappChat, WhatsappMessage, WhatsappChatRead, WhatsappUnreadStart
    # Counted chat by chat, up to the limit. One statement of a fixed shape: its cost is the rows, not the planning.
    # Only ids after both the start and the last one seen are read (`ix_whatsapp_messages_chat_id_id`).
    after = case(
        (r.last_read_message_id > start.start_message_id, r.last_read_message_id), else_=start.start_message_id
    )
    unseen = (
        select(m.id)
        .where(m.chat_id == c.id, m.id > after)
        # An old line's history stored later. Through `coalesce` (`ts` is never null) so that PostgreSQL does not take the
        # (chat_id, ts) index for it: that one goes through every message since the start, read ones included.
        .where(func.coalesce(m.ts, m.created_at) >= start.started_at)
        .where(m.from_me.is_(False), m.revoked_at.is_(None))
        .limit(MAX_UNREAD)
        .correlate(c, r, start)
        .subquery()
    )
    rows = db.execute(
        select(
            c.id, select(func.count()).select_from(unseen).scalar_subquery(), func.coalesce(r.marked_unread, false())
        )
        .select_from(c)
        .outerjoin(r, and_(r.chat_id == c.id, r.user_id == user_id))
        .outerjoin(start, start.user_id == user_id)  # no start yet: nothing counts
        .where(c.id.in_(chat_ids))
    )
    return {chat_id: (n, marked) for chat_id, n, marked in rows if n or marked}


def is_unread(db: Session, user_id: int):
    """SQL condition on a query over the chats: the user has something unread there, or marked it by hand. The rule of
    `counts`, stopping at the first message."""
    c, m, r = WhatsappChat, WhatsappMessage, WhatsappChatRead
    mine = select(r.last_read_message_id).where(r.user_id == user_id, r.chat_id == c.id).correlate(c).scalar_subquery()
    marked = exists().where(r.user_id == user_id, r.chat_id == c.id, r.marked_unread.is_(True))
    start = db.get(WhatsappUnreadStart, user_id)
    if start is None:
        return marked
    unseen = exists().where(
        m.chat_id == c.id,
        m.id > start.start_message_id,
        m.id > func.coalesce(mine, 0),
        func.coalesce(m.ts, m.created_at) >= start.started_at,
        m.from_me.is_(False),
        m.revoked_at.is_(None),
    )
    return or_(marked, unseen)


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
