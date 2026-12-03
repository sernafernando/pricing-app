"""Phone normalization for linking a phone to a GBP customer (waha-etapa1-diseno.md section c1), shared by the Anura
calls and the WhatsApp chats so both compare the same way.

- A value keeps its digits; `549`/`54` + 10 digits and `0` + 10 digits drop the prefix (so a mobile and a landline in
  any common written form become their 10 national digits).
- A customer field can hold several numbers, split on `/ ; , |` and the words `y` / `o`.
- Fewer than 8 digits is an internal extension or a short number: never a customer's phone.
- An old mobile written with `15` after the area (`0351 15 456-7890`, with or without `0`/`54`) drops the `15` and
  becomes its 10 national digits, so it matches exactly; a local `15` + 8 digits keeps the 8.
- A 10-digit number matches exactly; any other length (8-digit locals) by its last 8 digits.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Set, Tuple

MIN_DIGITOS = 8
NACIONAL = 10
SUFIJO = 8

_SEPARADORES = re.compile(r"[/;,|]|\s+[yo]\s+", re.IGNORECASE)
_PREFIJOS = ("549", "54", "0")


def _sin_15(digits: str) -> str:
    """An old mobile written area + `15` + number (12 digits) without the `15`: its 10 national digits. The only
    2-digit area is 11, then 3- and 4-digit areas are tried. A local mobile without area (`15` + 8) keeps its 8."""
    if len(digits) == NACIONAL and digits.startswith("15"):
        return digits[2:]
    if len(digits) != NACIONAL + 2:
        return digits
    posiciones = (2,) if digits.startswith("11") else (3, 4)
    for i in posiciones:
        if digits[i : i + 2] == "15":
            return digits[:i] + digits[i + 2 :]
    return digits


def normalizar(valor: Optional[str]) -> str:
    """The comparable digits of one phone (`""` when it has none)."""
    digits = re.sub(r"\D", "", valor or "")
    for prefix in _PREFIJOS:
        if digits.startswith(prefix) and len(digits) == len(prefix) + NACIONAL:
            return digits[len(prefix) :]
    for prefix in ("54", "0"):
        if digits.startswith(prefix) and len(digits) == len(prefix) + NACIONAL + 2:
            digits = digits[len(prefix) :]
            break
    return _sin_15(digits)


def externo(valor: Optional[str]) -> Optional[str]:
    """The normalized number of an outside party, or None for an internal extension, a short or missing number."""
    digits = normalizar(valor)
    return digits if len(digits) >= MIN_DIGITOS else None


def numeros(campo: Optional[str]) -> List[str]:
    """Every phone in a (possibly multi-number) field, normalized, in order, without repeats or short parts."""
    out: List[str] = []
    for parte in _SEPARADORES.split(campo or ""):
        numero = externo(parte)
        if numero and numero not in out:
            out.append(numero)
    return out


def claves(telefonos: Iterable[str]) -> Tuple[Set[str], Set[str]]:
    """The keys a normalized phone list is matched by: (10-digit numbers matched exactly, last 8 digits of the rest)."""
    exactos = {t for t in telefonos if len(t) == NACIONAL}
    sufijos = {t[-SUFIJO:] for t in telefonos if len(t) != NACIONAL and len(t) >= MIN_DIGITOS}
    return exactos, sufijos
