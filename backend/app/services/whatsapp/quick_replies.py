"""WhatsApp quick replies (owner 30/12). Who sees and changes each one: `shared_texts`. A reply only fills the box: it
never sends, and WhatsApp's own quick replies are not touched (WAHA doesn't give them)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.models.whatsapp_quick_reply import WhatsappQuickReply, WhatsappQuickReplyAssignment, WhatsappQuickReplyVariable
from app.services import shared_variables, text_variables
from app.services.shared_texts import NotAllowed, SharedTexts, View
from app.services.shared_variables import Carried
from app.services.text_variables import Repeated, key_of

REPLIES = SharedTexts(
    WhatsappQuickReply,
    WhatsappQuickReplyAssignment,
    parent="reply_id",
    order="shortcut",
    answers=WhatsappQuickReplyVariable,
)


@dataclass(frozen=True)
class Pasted:
    shortcut: str
    body: str
    replace: bool


def _owned(db: Session, user_id: Optional[int], shortcut: str) -> Optional[WhatsappQuickReply]:
    return db.query(WhatsappQuickReply).filter_by(created_by=user_id, shortcut_key=key_of(shortcut)).one_or_none()


def _repeated(shortcut: str) -> Repeated:
    return Repeated(f"Ya hay una respuesta con el atajo /{shortcut}")


def save(db: Session, user: Usuario, can_share: bool, *, shortcut: str, reply_id: Optional[int] = None, **data) -> View:
    # The shortcut is once per author, also when somebody else who can share changes it.
    old = None
    if reply_id is not None:
        view = REPLIES.one(db, user, can_share, reply_id)
        if not view.can_edit:
            raise NotAllowed()  # before the checks below, which tell what else its author has
        old = view.text
    author = old.created_by if old else user.id
    other = _owned(db, author, shortcut) if author else None
    if other is not None and other.id != reply_id:
        raise _repeated(shortcut)
    return REPLIES.save(db, user, can_share, text_id=reply_id, shortcut=shortcut, shortcut_key=key_of(shortcut), **data)


def save_many(db: Session, user: Usuario, can_share: bool, rows: Sequence[Pasted]) -> None:
    """The pasted ones, all or none. One of mine with the same shortcut takes the new text only when asked to."""
    keys = [key_of(row.shortcut) for row in rows]
    mine = REPLIES.mine_to_change(db, user, can_share, WhatsappQuickReply.shortcut_key.in_(keys))
    old = {reply.shortcut_key: reply for reply in mine}
    seen: set[str] = set()
    for key, row in zip(keys, rows):
        if key in seen or (key in old and not row.replace):
            raise _repeated(row.shortcut)
        seen.add(key)
    for key, row in zip(keys, rows):
        reply = old.get(key) or WhatsappQuickReply(shortcut=row.shortcut, shortcut_key=key, created_by=user.id)
        reply.body, reply.updated_by = row.body, user.id
        db.add(reply)
    db.commit()


def carried(db: Session, user: Usuario, can_share: bool, views: Sequence[View]) -> dict[int, Carried]:
    """The variables of each reply, by its id."""
    return shared_variables.carried(db, user, can_share, REPLIES, views)


def usable_variables(db: Session, user: Usuario) -> set[int]:
    """The ids of the variables this user can put in a message: mine, the shared ones and those I get with a reply."""
    direct = {v.text.id for v in text_variables.VARIABLES.visible(db, user, can_share=False)}
    replies = carried(db, user, False, REPLIES.visible(db, user, can_share=False))
    return direct | {v.id for found in replies.values() for v in found.variables}
