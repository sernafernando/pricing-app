"""WhatsApp quick replies (owner 30/12). Who sees and changes each one: `shared_texts`. A reply only fills the box: it
never sends, and WhatsApp's own quick replies are not touched (WAHA doesn't give them)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.models.whatsapp_quick_reply import WhatsappQuickReply, WhatsappQuickReplyAssignment
from app.services import text_variables
from app.services.shared_texts import SharedTexts, View, WrongRecipients
from app.services.text_variables import Repeated, key_of

REPLIES = SharedTexts(WhatsappQuickReply, WhatsappQuickReplyAssignment, parent="reply_id", order="shortcut")


@dataclass(frozen=True)
class Pasted:
    shortcut: str
    body: str
    replace: bool


def _owned(db: Session, user_id: Optional[int], shortcut: str) -> Optional[WhatsappQuickReply]:
    return db.query(WhatsappQuickReply).filter_by(created_by=user_id, shortcut_key=key_of(shortcut)).one_or_none()


def _repeated(shortcut: str) -> Repeated:
    return Repeated(f"Ya hay una respuesta con el atajo /{shortcut}")


def _keep_private(db: Session, user: Usuario, can_share: bool, reply: WhatsappQuickReply, body: str) -> None:
    """Somebody else's reply is filled in with its author's variables: who changes it can't add one they don't see."""
    carried = text_variables.in_texts(db, [(0, reply.created_by, reply.body), (1, reply.created_by, body)])
    known = {v.text.id for v in [*carried[0], *text_variables.VARIABLES.visible(db, user, can_share)]}
    added = [f"{{{v.text.name}}}" for v in carried[1] if v.text.id not in known]
    if added:
        raise WrongRecipients(
            f"No podés agregar {', '.join(added)}: es una variable privada de quien creó la respuesta"
        )


def save(db: Session, user: Usuario, can_share: bool, *, shortcut: str, reply_id: Optional[int] = None, **data) -> View:
    # The shortcut is once per author, also when somebody else who can share changes it.
    old = None if reply_id is None else REPLIES.one(db, user, can_share, reply_id).text
    author = old.created_by if old else user.id
    if old and author != user.id:
        _keep_private(db, user, can_share, old, data["body"])
    other = _owned(db, author, shortcut) if author else None
    if other is not None and other.id != reply_id:
        raise _repeated(shortcut)
    return REPLIES.save(db, user, can_share, text_id=reply_id, shortcut=shortcut, shortcut_key=key_of(shortcut), **data)


def save_many(db: Session, user: Usuario, can_share: bool, rows: Sequence[Pasted]) -> None:
    """The pasted ones, all or none. One of mine with the same shortcut takes the new text only when asked to."""
    seen: set[str] = set()
    changes = []
    for row in rows:
        old = _owned(db, user.id, row.shortcut)
        if key_of(row.shortcut) in seen or (old is not None and not row.replace):
            raise _repeated(row.shortcut)
        seen.add(key_of(row.shortcut))
        changes.append((row, REPLIES.to_change(db, user, can_share, old.id).text if old else None))
    for row, old in changes:
        reply = old or WhatsappQuickReply(shortcut=row.shortcut, shortcut_key=key_of(row.shortcut), created_by=user.id)
        reply.body, reply.updated_by = row.body, user.id
        db.add(reply)
    db.commit()


def variables_of(db: Session, views: Sequence[View]) -> dict[int, list[View]]:
    """The variables each reply carries, by reply id."""
    return text_variables.in_texts(db, [(v.text.id, v.text.created_by, v.text.body) for v in views])


def usable_variables(db: Session, user: Usuario) -> set[int]:
    """The ids of the variables this user can put in a message: mine, the shared ones and those of the replies I use."""
    direct = {v.text.id for v in text_variables.VARIABLES.visible(db, user, can_share=False)}
    carried = variables_of(db, REPLIES.visible(db, user, can_share=False))
    return direct | {v.text.id for views in carried.values() for v in views}
