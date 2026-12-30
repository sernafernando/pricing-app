"""Whether a customer's message only closes the conversation (owner 30/12: "gracias", "ok", "dale", "perfecto", a 👍 or a
sticker). A closed list over the whole message, never "contains gracias": anything else in it (a question, an order, a
number, an unknown word or emoji, a photo, an audio) leaves the chat waiting for an answer. Reads no database."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

TEXT_KINDS = frozenset({"conversation", "extendedTextMessage"})
STICKER = "stickerMessage"
# Not here on purpose: "listo" and "ya está" may say "I already paid", "sí" answers something.
_WORDS = (
    "muchisimas gracias|muchas gracias|mil gracias|gracias|okey|okay|oka|ok|dale|perfecto|genial|buenisimo|"
    "excelente|barbaro|joya"
)
_CLOSING = re.compile(rf"(?:{_WORDS})(?: (?:{_WORDS}))*")
_EMOJI = re.compile("[👍👌🙏🙌👏🤝🙂😊😀😃😄😁😉☺❤💪🤗]")
# Skin tones, the emoji variation selector and the joiner: they change how an emoji looks, not what it is.
_EMOJI_LOOK = re.compile("[\U0001f3fb-\U0001f3ff\ufe0f\u200d]")
_SIGNS = re.compile(r"[\s.,;:!¡()*_~\"'-]+")  # not "?": a question never closes
_STRETCHED = re.compile(r"([a-z])\1{2,}")  # "graciasss", "okkk"


def asks(text: Optional[str]) -> bool:
    return bool(text) and ("?" in text or "¿" in text)


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c) or c == "\ufe0f")


def is_closing(message: Any) -> bool:
    """`message`: a stored `WhatsappMessage` of the customer (or anything with its fields)."""
    if message.revoked_at is not None or asks(message.reply_to_body):
        return False
    if message.kind == STICKER:
        return True
    if message.kind not in TEXT_KINDS or message.has_media or message.contactos:
        return False
    text = _EMOJI_LOOK.sub("", _plain(message.body or ""))
    words = _SIGNS.sub(" ", _EMOJI.sub(" ", text)).strip()
    if not words:
        return bool(_EMOJI.search(text))  # only closing emojis; signs alone say nothing
    return _CLOSING.fullmatch(_STRETCHED.sub(r"\1", words)) is not None
