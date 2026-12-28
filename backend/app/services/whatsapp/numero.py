"""The phone number a line belongs to, and the gate that keeps another phone's chats out (PR "link the phone", owner
28/12: "Lo desvinculamos y no guardamos ninguno de sus chats").

WAHA links whoever scans the QR. So before anything is stored, the number WAHA says is connected (`me.id`) is compared
with the line's (`whatsapp_phones.numero`): another one, or unknown, stores nothing. It holds however the phone was
linked, also from WAHA's own dashboard."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Mapping, Optional

from app.models.whatsapp import WhatsappPhone

# A line without a number takes the connected one only while it was being read until now: that is the phone it already
# had (the lines from before the column). Any other line needs whoever configures it to type the number first.
# One hour: twice the slowest reading of a healthy line (30 minutes).
VIVA = timedelta(hours=1)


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


def _reciente(momento: Optional[datetime], ahora: datetime) -> bool:
    if momento is None:
        return False
    momento = momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento
    return momento >= ahora - VIVA


def viva(phone: WhatsappPhone, ahora: datetime) -> bool:
    """Whether the line was being read until now, so without a number it takes the connected phone's."""
    return _reciente(phone.webhook_last_at, ahora) or _reciente(phone.last_reconciled_at, ahora)


def rechazo(phone: WhatsappPhone, conectado: Optional[str], ahora: datetime) -> Optional[str]:
    """Why nothing read from the phone `conectado` may be stored on this line; None when it may. Fills the number of a
    line that has none and was being read until now (the caller commits)."""
    if conectado is None:
        return "sin_conectado"
    if phone.numero is None:
        if not viva(phone, ahora):
            return "falta_numero"
        phone.numero = conectado
    return None if mismo_numero(phone.numero, conectado) else "otro_numero"
