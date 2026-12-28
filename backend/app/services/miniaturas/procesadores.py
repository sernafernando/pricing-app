"""A processor line's own logo: the file the app comes with, and the data that contradict each other.

A wrong logo sells another processor, so when the maker, the line and the model cannot all be true there is no logo.
Only what is certain counts: an unknown line or model contradicts nothing.
"""

from __future__ import annotations

import re
from typing import Optional

FABRICA = "fabrica"  # the folder with the logos the app comes with

_MARCA_DE = (
    (re.compile(r"Core\b|Celeron|Pentium|Processor N", re.IGNORECASE), "Intel"),
    (re.compile(r"Ryzen|Athlon", re.IGNORECASE), "AMD"),
    # AMD has an A9 and an A10 too, and Intel an m3.
    (re.compile(r"(?:A1[4-9]|M[1-9])\b"), "Apple"),
    (re.compile(r"Snapdragon", re.IGNORECASE), "Qualcomm"),
)

# (line, models that belong to another one).
_MODELO_DE_OTRA = (
    # 120U, 240H, 225U, 258V: Core and Core Ultra, often written "i5". The N350 and N355 are Core 3.
    (re.compile(r"Core i\d"), re.compile(r"[12]\d\d(?:U|H|HX|V)|N35\d")),
    # Core Ultra's end in 5 (225U) or in V (258V); the N305 is a Core i3.
    (re.compile(r"Core \d"), re.compile(r"[12]\d5(?:U|H|HX)|2\d\dV|N30\d")),
    (re.compile(r"Core Ultra \d"), re.compile(r"[12]\d0[UH]")),
    # 330 to 395 and 430 to 475 are Ryzen AI, with its own logo; five digits and 1235U are Intel's.
    (re.compile(r"Ryzen \d"), re.compile(r"(?:3[3-9]\d|4[3-7]\d)(?:HX)?|\d{5}[A-Z]*|1[0-3]\d\d[UPG]\d?")),
)


def contradiccion(marca: Optional[str], linea: Optional[str], modelo: Optional[str]) -> Optional[str]:
    """`Intel con Ryzen 3`, `Core i5 con modelo 120U`; None when nothing contradicts."""
    if not linea:
        return None
    duenio = next((m for patron, m in _MARCA_DE if patron.match(linea)), None)
    if marca and duenio and marca != duenio:
        return f"{marca} con {linea}"
    if modelo and any(de.fullmatch(linea) and otra.fullmatch(modelo) for de, otra in _MODELO_DE_OTRA):
        return f"{linea} con modelo {modelo}"
    return None


def archivo_de_fabrica(linea: str) -> str:
    """Where the line's factory logo is, inside the uploads folder of the images."""
    nombre = re.sub(r"[^a-z0-9]+", "-", linea.casefold().replace("+", " plus")).strip("-")
    return f"{FABRICA}/{nombre}.png"
