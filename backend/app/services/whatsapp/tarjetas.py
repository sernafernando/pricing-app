"""A contact card (vCard) of a WhatsApp message: what Pricing keeps of it, the name and the phones. It holds somebody's
personal data: it lives only in the message, and never goes to a log nor to the audit."""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence

TIPO_UNA, TIPO_VARIAS = "contactMessage", "contactsArrayMessage"  # the message's kind, as GOWS names it
MAX_TARJETAS = 100
_MAX_NOMBRE, _MAX_TELEFONO, _MAX_TELEFONOS = 200, 40, 10

# A NUL or half a surrogate pair: jsonb refuses it, and the card would stop the page of messages it came in.
_NO_SE_GUARDA = re.compile("[\x00\ud800-\udfff]")


def _texto(valor: str) -> str:
    """A vCard value without its escapes (`\\,` `\\;` `\\n`), in one line, and without what Postgres refuses to store."""
    valor = re.sub(r"\\(.)", lambda m: " " if m[1] in "nN" else m[1], valor)
    return " ".join(_NO_SE_GUARDA.sub("", valor).split())


def leer_vcard(vcard: Any, mostrado: Optional[str] = None) -> dict[str, Any]:
    """`{"nombre", "telefonos"}` of a vCard. A phone on WhatsApp is its digits (`waid`), any other stays as written.
    `mostrado`: the name WhatsApp shows, for a card without one. Never fails: what cannot be read is left empty."""
    nombre = armado = None
    telefonos: list[str] = []
    crudo = vcard if isinstance(vcard, str) else ""
    for linea in re.sub(r"\r?\n[ \t]", "", crudo).splitlines():  # a long line goes on in the next, indented
        clave, _, valor = linea.partition(":")
        propiedad, *parametros = clave.split(";")
        propiedad = propiedad.rsplit(".", 1)[-1].upper()  # "item1.TEL"
        if propiedad == "FN":
            nombre = nombre or _texto(valor)
        elif propiedad == "N":
            partes = [_texto(x) for x in re.split(r"(?<!\\);", valor)] + [""] * 5
            apellido, de_pila, otros, prefijo, sufijo = partes[:5]
            armado = " ".join(x for x in (prefijo, de_pila, otros, apellido, sufijo) if x)
        elif propiedad == "TEL":
            waid = next((x[5:] for x in parametros if x.lower().startswith("waid=")), "")
            telefono = (re.sub(r"[^0-9]", "", waid) or _texto(valor))[:_MAX_TELEFONO]
            if telefono and telefono not in telefonos and len(telefonos) < _MAX_TELEFONOS:
                telefonos.append(telefono)
    nombre = nombre or armado or (_texto(mostrado) if isinstance(mostrado, str) else "")
    return {"nombre": nombre[:_MAX_NOMBRE] or None, "telefonos": telefonos}


def de_mensaje(raw: Mapping[str, Any], kind: Optional[str], contenido: Any) -> Optional[list[dict[str, Any]]]:
    """The cards of a WAHA message: WAHA's own list (`vCards`), else the message's. None when it has none, or none could
    be read (a later read may bring them)."""
    if kind not in (TIPO_UNA, TIPO_VARIAS) or not isinstance(contenido, dict):
        return None
    propias = [contenido] if kind == TIPO_UNA else contenido.get("contacts") or []
    propias = [x if isinstance(x, dict) else {} for x in propias]
    vcards = raw.get("vCards") or [x.get("vcard") for x in propias]
    nombres = [x.get("displayName") for x in propias] + [None] * len(vcards)
    leidas = [leer_vcard(v, n) for v, n in zip(vcards[:MAX_TARJETAS], nombres)]
    return [x for x in leidas if x["nombre"] or x["telefonos"]] or None


def en_texto(contactos: Optional[Sequence[Mapping[str, Any]]]) -> Optional[str]:
    """A card in one line, for the quote of its message."""
    if not contactos:
        return None
    nombres = ", ".join(c.get("nombre") or "sin nombre" for c in contactos)
    return f"{'Contacto' if len(contactos) == 1 else 'Contactos'}: {nombres}"
