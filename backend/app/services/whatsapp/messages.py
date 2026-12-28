"""A WAHA (GOWS) message, as returned by `GET /chats/all/messages`, mapped to the row we store.

Only what stage 1 needs is kept: no `_data` blob (it carries `messageSecret`/`mediaKey` and thumbnails), no
contact names but the ones of a contact card, no media bytes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Iterable, Mapping, Optional

from app.services.whatsapp.tarjetas import de_mensaje

_NOT_A_KIND = "messageContextInfo"


@dataclass(frozen=True)
class MappedMessage:
    waha_id: str
    chat_jid: str
    chat_key: str
    peer_phone: Optional[str]
    is_group: bool
    from_me: bool
    sender_jid: Optional[str]
    ts: datetime
    kind: Optional[str]
    body: Optional[str]
    reply_to_waha_id: Optional[str]
    ack: Optional[int]
    has_media: bool
    media_mimetype: Optional[str]
    media_size: Optional[int]
    reply_to_body: Optional[str] = None  # the quoted text WhatsApp sends along (shown when we lack the quoted one)
    contactos: Optional[list[dict[str, Any]]] = None  # a contact card: its names and phones (`tarjetas`)


def chat_jid(raw: Mapping[str, Any]) -> Optional[str]:
    info = (raw.get("_data") or {}).get("Info") or {}
    return info.get("Chat") or raw.get("from")


PHONE_SUFFIXES = ("@c.us", "@s.whatsapp.net")


def _digits(jid: str) -> Optional[str]:
    user = re.sub(r"\D", "", jid.split("@")[0].split(":")[0])
    return user or None


def chat_identity(jid: str, lid_to_phone: Mapping[str, str]) -> tuple[str, Optional[str], bool]:
    """(chat_key, peer_phone, is_group). A 1:1 chat is keyed by the other side's phone, which WhatsApp hides
    behind a `@lid` for most chats; a LID with no mapping yet keeps the LID itself as the key."""
    if jid.endswith("@g.us"):
        return jid, None, True
    if jid.endswith("@lid"):
        phone = lid_to_phone.get(jid)
        return (phone, phone, False) if phone else (jid, None, False)
    phone = _digits(jid) if jid.endswith(PHONE_SUFFIXES) else None  # a channel or broadcast id is not a phone
    return (phone, phone, False) if phone else (jid, None, False)


def unresolved_lids(page: Iterable[Mapping[str, Any]], lid_to_phone: Mapping[str, str]) -> set[str]:
    return {j for j in (chat_jid(m) for m in page) if j and j.endswith("@lid") and j not in lid_to_phone}


def map_message(raw: Mapping[str, Any], lid_to_phone: Mapping[str, str]) -> Optional[MappedMessage]:
    """None when the item lacks an id, a timestamp or a chat (nothing to key it by)."""
    jid = chat_jid(raw)
    if not raw.get("id") or not raw.get("timestamp") or not jid:
        return None
    chat_key, peer_phone, is_group = chat_identity(jid, lid_to_phone)
    proto = (raw.get("_data") or {}).get("Message") or {}
    kind = next((k for k in proto if k != _NOT_A_KIND), None)
    content = proto.get(kind) if kind else None
    media = raw.get("media") or {}
    has_media = bool(raw.get("hasMedia"))
    size = content.get("fileLength") if isinstance(content, dict) and has_media else None
    return MappedMessage(
        waha_id=raw["id"],
        chat_jid=jid,
        chat_key=chat_key,
        peer_phone=peer_phone,
        is_group=is_group,
        from_me=bool(raw.get("fromMe")),
        sender_jid=raw.get("participant") if is_group else None,
        ts=datetime.fromtimestamp(int(raw["timestamp"]), UTC),
        kind=kind,
        body=raw.get("body") or None,
        reply_to_waha_id=(raw.get("replyTo") or {}).get("id"),
        ack=raw.get("ack"),
        has_media=has_media,
        media_mimetype=media.get("mimetype") if has_media else None,
        media_size=int(size) if size is not None else None,
        reply_to_body=(raw.get("replyTo") or {}).get("body") or None,
        contactos=de_mensaje(raw, kind, content),
    )
