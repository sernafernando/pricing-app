"""WAHA (GOWS engine) message payloads shaped like the ones captured on 2026-12-02 (handoffs/waha-exploracion.md).

Redacted: every phone, LID and id here is made up, and every text is a run of "x" of the captured length, so no
customer data lives in the repo. The shape (keys, nesting, which fields are null) is the captured one.
"""

from __future__ import annotations

from typing import Any, Optional

OWN_PHONE = "5491100000801"
CUSTOMER_LID = "100000000000351@lid"
CUSTOMER_PHONE = "5491100000123"
UNMAPPED_LID = "100000000000999@lid"
GROUP = "120363000000000201@g.us"
GROUP_MEMBER_LID = "100000000000073@lid"

LIDS = [{"lid": CUSTOMER_LID, "pn": f"{CUSTOMER_PHONE}@c.us"}]
# /api/contacts/all rows as WAHA (GOWS) returns them: id (`@lid` or `@c.us`), name (saved by the seller) and pushname
# (the contact's WhatsApp profile name); an absent one comes as "". Names invented.
CUSTOMER_PUSHNAME = "Cliente Uno"
SAVED_NAME = "Distribuidora Ejemplo"
OTHER_PHONE = "5491100000456"
CONTACTS = [
    {"id": CUSTOMER_LID, "name": "", "pushname": CUSTOMER_PUSHNAME},
    {"id": f"{OTHER_PHONE}@c.us", "name": SAVED_NAME, "pushname": "Perfil Ejemplo"},
    {"id": UNMAPPED_LID, "name": "", "pushname": ""},
]


def message(
    msg_id: str,
    *,
    chat: str = CUSTOMER_LID,
    from_me: bool = False,
    ts: int = 1796200000,
    kind: str = "conversation",
    text_len: int = 12,
    ack: Optional[int] = None,
    participant: Optional[str] = None,
    mimetype: Optional[str] = None,
    file_length: Optional[int] = None,
    reply_to: Optional[str] = None,
) -> dict[str, Any]:
    """One `GET /api/{session}/chats/all/messages` item."""
    is_group = chat.endswith("@g.us")
    waha_id = f"{str(from_me).lower()}_{chat}_{msg_id}" + (f"_{participant}" if participant else "")
    text = "x" * text_len
    if kind == "conversation":
        proto: Any = text
    elif kind == "extendedTextMessage":
        proto = {"text": text, "contextInfo": {"stanzaID": reply_to} if reply_to else {}}
    else:
        proto = {"mimetype": mimetype, "fileLength": file_length, "caption": text, "mediaKey": "<redacted>"}
    has_media = mimetype is not None
    return {
        "id": waha_id,
        "timestamp": ts,
        "from": chat,
        "fromMe": from_me,
        "source": "app",
        "to": participant if is_group else None,
        "participant": participant,
        "hasMedia": has_media,
        "media": {"url": None, "mimetype": mimetype} if has_media else None,
        "ack": ack,
        "ackName": {None: "UNKNOWN", 1: "SERVER", 2: "DEVICE", 3: "READ", 4: "PLAYED"}[ack],
        "replyTo": {"id": reply_to, "participant": None, "body": "x" * 5, "hasMedia": False} if reply_to else None,
        "location": None,
        "vCards": None,
        "body": text,
        "isGroupStatus": False,
        "_data": {
            "Info": {
                "Chat": chat,
                "Sender": participant or (f"{OWN_PHONE}:2@s.whatsapp.net" if from_me else chat),
                "IsFromMe": from_me,
                "IsGroup": is_group,
                "ID": msg_id,
                "Type": "",
                "MediaType": "",
                "Edit": "",
                "PushName": "<name present>",
                "Timestamp": "2026-12-02T17:27:14Z",
            },
            "Message": {kind: proto, "messageContextInfo": {"messageSecret": "<redacted>"}},
            "IsEdit": False,
        },
    }
