"""WhatsApp live (owner 23/12: "se tiene que ... entrar el mensaje como un chat"): tells the open inboxes which chats
and messages changed, over the app's SSE (Redis pub/sub, so it reaches every API worker), like mail.

One event per user, on that user's own channel, naming only the chats he may read (`readers_by_user`, the inbox's own
rule): nobody else learns that a chat moved, a familiar one included. It carries ids, never a text, a name or a phone:
the browser then asks for just those messages and rows, where permission is checked again. A batch too long to list
(a backfill) is one `{"resync": true}`: the browser asks for what is after its last message."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.sse import sse_publish_any_process
from app.services.whatsapp_accesos import borrowers
from app.services.whatsapp_bandeja import lent_chats_showing, readers_by_user

logger = logging.getLogger(__name__)

CHANNEL = "whatsapp:changed"
MAX_CHATS = 50
MAX_MESSAGES = 200  # what one read by ids takes (`message_ids`)


@dataclass
class Changes:
    """The messages stored or changed in one commit: `{chat_id: {message_id: is it new}}`."""

    by_chat: dict[int, dict[int, bool]] = field(default_factory=dict)

    def add(self, chat_id: int, message_id: int, *, new: bool) -> None:
        messages = self.by_chat.setdefault(chat_id, {})
        messages[message_id] = messages.get(message_id, False) or new

    def __bool__(self) -> bool:
        return bool(self.by_chat)


def _payload(changes: Changes, chat_ids: set[int]) -> dict[str, Any]:
    if len(chat_ids) > MAX_CHATS or sum(len(changes.by_chat[c]) for c in chat_ids) > MAX_MESSAGES:
        return {"resync": True}
    return {
        "chats": [
            {
                "chat_id": c,
                "message_ids": sorted(changes.by_chat[c]),
                "new": any(changes.by_chat[c].values()),  # False: only ticks moved, the chat list stays as it is
            }
            for c in sorted(chat_ids)
        ]
    }


def publish_seen(user_id: int, chat_id: int, origin: Optional[str] = None) -> None:
    """The user saw a chat, or marked it as unread: only their own other tabs ask for its row again
    (`origin`: the tab that did it, which has it already)."""
    data = {"chats": [{"chat_id": chat_id, "message_ids": [], "new": True}]}
    if origin:
        data["origin"] = origin
    sse_publish_any_process(CHANNEL, data, usuario_id=user_id)  # never raises


def publish_assigned(db: Session, chat_ids: Sequence[int]) -> None:
    """The seller of these chats changed (linked, handed off, or the customer's): who reads them asks for their rows
    again, and the top bar for its counts. Call it after the commit; best-effort, like `publish_changes`."""
    if not chat_ids:
        return
    try:
        for user_id, ids in readers_by_user(db, chat_ids).items():
            data = {"chats": [{"chat_id": c, "message_ids": [], "new": True} for c in sorted(ids)]}
            sse_publish_any_process(
                CHANNEL, data if len(ids) <= MAX_CHATS else {"resync": True}, usuario_id=user_id
            )  # never raises
    except Exception as error:  # noqa: BLE001 - see `publish_changes`
        logger.warning("whatsapp live: could not tell the open inboxes (%s)", type(error).__name__)
        db.rollback()


def publish_access_changed(user_id: int) -> None:
    """The user got or lost a grant to a customer's chats: their open inboxes and top bar ask again. It names no chat:
    who lost it may no longer learn about them."""
    sse_publish_any_process(CHANNEL, {"resync": True}, usuario_id=user_id)  # never raises


def publish_line_covers(db: Session, phone_id: int) -> None:
    """What whoever covers this line may read changed (a number was marked as familiar): the same notice, naming no
    chat. Call it after the commit; best-effort, like `publish_changes`."""
    try:
        for user_id in borrowers(db, phone_id):
            publish_access_changed(user_id)
    except Exception as error:  # noqa: BLE001 - see `publish_changes`
        logger.warning("whatsapp live: could not tell who covers a line (%s)", type(error).__name__)
        db.rollback()


def _in_lent_chats(db: Session, changes: Changes) -> Changes:
    """`changes` plus the lent chats that show some of those messages: the ones answered by another line."""
    seen = {m: new for messages in changes.by_chat.values() for m, new in messages.items()}
    rows = lent_chats_showing(db, list(seen))
    if not rows:
        return changes
    everything = Changes({chat_id: dict(messages) for chat_id, messages in changes.by_chat.items()})
    for chat_id, message_id in rows:
        everything.add(chat_id, message_id, new=seen[message_id])
    return everything


def publish_changes(db: Session, changes: Changes) -> None:
    """Call it after the commit. Best-effort: the message is stored already, so a failure here is logged (its type
    only) and never reaches the caller; the browser catches up on its next connection."""
    if not changes:
        return
    try:
        changes = _in_lent_chats(db, changes)
        for user_id, chat_ids in readers_by_user(db, list(changes.by_chat)).items():
            sse_publish_any_process(CHANNEL, _payload(changes, chat_ids), usuario_id=user_id)  # never raises
    except Exception as error:  # noqa: BLE001 - see above
        logger.warning("whatsapp live: could not tell the open inboxes (%s)", type(error).__name__)
        db.rollback()
