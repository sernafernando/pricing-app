"""The phone number a line belongs to, and the gate that keeps another phone's chats out (PR "link the phone", owner
28/12: "Lo desvinculamos y no guardamos ninguno de sus chats").

WAHA links whoever scans the QR. So before anything is stored, the number WAHA says is connected (`me.id`) is compared
with the line's (`whatsapp_phones.numero`): another one, or unknown, stores nothing. It holds however the phone was
linked, also from WAHA's own dashboard. The number is always written by a person, never taken from the phone connected:
somebody may scan with the wrong one (owner 28/12)."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from app.models.whatsapp import WhatsappPhone


def mismo_numero(a: Optional[str], b: Optional[str]) -> bool:
    """Whether two numbers are the same phone. An Argentine one compares without the 9 after 54: people's typed numbers
    are always stored with it, and WhatsApp names a landline without it."""

    def base(numero: str) -> str:
        return f"54{numero[3:]}" if numero.startswith("549") and len(numero) == 13 else numero

    return bool(a and b) and base(a) == base(b)


def numero_de(me: Any) -> Optional[str]:
    """The digits of WAHA's `me.id` ("5491100000001@c.us", or "…:12@s.whatsapp.net" with its device); None when it has
    no phone number (not connected, or only a hidden id)."""
    jid = me.get("id") if isinstance(me, Mapping) else None
    if not isinstance(jid, str):
        return None
    usuario, _, servidor = jid.partition("@")
    digitos = usuario.split(":")[0]
    return digitos if servidor in ("c.us", "s.whatsapp.net") and digitos.isascii() and digitos.isdigit() else None


def rechazo(phone: WhatsappPhone, conectado: Optional[str]) -> Optional[str]:
    """Why nothing read from the phone `conectado` may be stored on this line, nor sent from it; None when it may."""
    if conectado is None:
        return "sin_conectado"
    if phone.numero is None:
        return "falta_numero"
    return None if mismo_numero(phone.numero, conectado) else "otro_numero"
