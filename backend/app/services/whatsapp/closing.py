"""Whether a customer's message only closes the conversation (owner 30/12: "gracias", "ok", "dale", "perfecto", a 👍 or a
sticker). A closed list over the whole message, never "contains gracias": anything else in it (a question, an order, a
number, an unknown word or emoji, a photo, an audio) leaves the chat waiting for an answer. Reads no database."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

TEXT_KINDS = frozenset({"conversation", "extendedTextMessage"})
STICKER = "stickerMessage"
_SPOKEN = frozenset({"audioMessage", "videoMessage", "ptvMessage"})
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

# What we wrote, over the plain text (`_words_of`). "decime si te lo reservo" and "pasame tu DNI" ask without a sign
# (owner 30/12); "cualquier cosa avisame" does not.
ASKING = (
    r"\b((decime|decinos|digame|diganos|me decis|nos decis|me dice|nos dice|contame|contanos"
    r"|avisame|avisanos|aviseme|me avisas|nos avisas|me avisa|nos avisa)"
    r" (si|que|cual|cuales|cuando|cuanto|cuantos|cuanta|cuantas|como|donde|quien)"
    r"|(confirmame|confirmanos|confirmeme|me confirmas|nos confirmas|me confirma|nos confirma"
    r"|pasame|pasanos|paseme|me pasas|nos pasas|me pasa|nos pasa"
    r"|mandame|mandanos|mandeme|me mandas|nos mandas|me manda|nos manda|enviame|envianos|me envias|nos envias)"
    r" [a-z0-9]+)\b"
)
# A promise of an answer: "dejame averiguar y te aviso". Wide on purpose: in doubt the chat stays pending.
PROMISING = (
    r"\b(dejame|dejanos|esperame|esperanos|aguardame|aguardanos|bancame|aguantame|aguarda|aguarde|espera un|espere un"
    r"|(dame|danos|deme|denos) (un|unos|una|[0-9]+)"
    r"|averiguo|averiguamos|averiguando|consulto|consultamos|consultando|pregunto|preguntamos|preguntando"
    r"|chequeo|chequeamos|chequeando|verifico|verificamos|verificando|reviso|revisamos|revisando"
    r"|aviso|avisamos|avisare|confirmo|confirmamos|confirmare|respondo|respondemos|contesto|contestamos"
    r"|me fijo|nos fijamos|en un rato|en un ratito|en breve|a la brevedad|al tanto"
    r"|(lo|la|los|las) (veo|vemos)|viendo|viendolo|y (te|le|les) (digo|decimos)"
    r"|(voy a|vamos a|tengo que|tenemos que|estamos por|estoy por) "
    r"(averiguar|consultar|preguntar|chequear|verificar|revisar|avisar|confirmar|ver|fijar)"
    r"(me|te|le|lo|la|los|las|nos)*"
    r"|(ya|ahora|ahi|luego|despues|mas tarde|manana) (te|le|les) ((lo|la|los|las) )?"
    r"(paso|pasamos|mando|mandamos|envio|enviamos|digo|decimos|escribo|escribimos|llamo|llamamos|cotizo|cotizamos)"
    r"|(te|le|les|se) ((lo|la|los|las) )?"
    r"(paso|pasamos|mando|mandamos|envio|enviamos|digo|decimos|escribo|escribimos|llamo|llamamos|cotizo|cotizamos)"
    r" (en cuanto|cuando|apenas|ni bien|luego|despues|mas tarde|manana|a la tarde|en un))\b"
)
_ASKING, _PROMISING = re.compile(ASKING), re.compile(PROMISING)


def _words_of(text: str) -> str:
    return _SIGNS.sub(" ", _plain(text))


def asks(text: Optional[str]) -> bool:
    return bool(text) and ("?" in text or "¿" in text or _ASKING.search(_words_of(text)) is not None)


def promises(text: Optional[str]) -> bool:
    """Whether a text of ours says that an answer is still to come."""
    return bool(text) and _PROMISING.search(_words_of(text)) is not None


def leaves_pending(message: Any) -> bool:
    """Whether after this message of ours a "gracias" closes nothing: it asks, it promises an answer, or nobody can
    tell (an audio or a video without text)."""
    if message.body:
        return asks(message.body) or promises(message.body)
    return message.kind in _SPOKEN or (message.media_mimetype or "").startswith(("audio/", "video/"))


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c) or c == "\ufe0f")


def is_closing(message: Any) -> bool:
    """`message`: a stored message of the customer (or anything with its fields)."""
    if message.revoked_at is not None or asks(message.reply_to_body) or promises(message.reply_to_body):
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
