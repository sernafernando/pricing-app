"""Files attached to a mail sent from Pricing (odd/tasks/mail-attachments-formatting.md S2).

At most `MAX_ARCHIVOS` files and `MAX_BYTES` in total (under the 15M nginx body limit), read with a bound so an
oversized upload never lands whole in memory. A name keeps only its last path segment, without control characters
and at most `MAX_NOMBRE` long; its type comes from a vetted extension list, never from what the browser said, else
`application/octet-stream`. Nothing here is kept: the files only travel inside the sent mail.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass

from starlette.datastructures import UploadFile

MAX_ARCHIVOS = 10
MAX_BYTES = 10 * 1024 * 1024
MAX_NOMBRE = 150
NOMBRE_POR_DEFECTO = "adjunto"
_EXTENSION_MAX = 20

TIPOS = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".zip": "application/zip",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
}

ERROR_CANTIDAD = f"Podés adjuntar hasta {MAX_ARCHIVOS} archivos por mail"
ERROR_TAMANO = f"Los adjuntos superan los {MAX_BYTES // (1024 * 1024)} MB en total"


class AdjuntoInvalido(ValueError):
    """The files break a limit: `estado` is the HTTP status, the message is what the user sees."""

    def __init__(self, estado: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.estado = estado


@dataclass(frozen=True)
class Adjunto:
    nombre: str
    tipo: str
    datos: bytes


def nombre_seguro(nombre: str | None) -> str:
    """The last path segment, without control characters, at most `MAX_NOMBRE` long keeping the extension."""
    base = re.split(r"[\\/]", nombre or "")[-1]
    base = "".join(c for c in base if not unicodedata.category(c).startswith("C")).strip()
    if not base:
        return NOMBRE_POR_DEFECTO
    if len(base) <= MAX_NOMBRE:
        return base
    raiz, extension = os.path.splitext(base)
    extension = extension if len(extension) <= _EXTENSION_MAX else ""
    return raiz[: MAX_NOMBRE - len(extension)] + extension


def tipo_de(nombre: str) -> str:
    return TIPOS.get(os.path.splitext(nombre)[1].lower(), "application/octet-stream")


async def leer(archivos: list[UploadFile]) -> list[Adjunto]:
    """The uploaded files within the limits, else `AdjuntoInvalido` before anything is sent."""
    if len(archivos) > MAX_ARCHIVOS:
        raise AdjuntoInvalido(413, ERROR_CANTIDAD)
    adjuntos, restante = [], MAX_BYTES
    for archivo in archivos:
        datos = await archivo.read(restante + 1)
        if len(datos) > restante:
            raise AdjuntoInvalido(413, ERROR_TAMANO)
        restante -= len(datos)
        nombre = nombre_seguro(archivo.filename)
        adjuntos.append(Adjunto(nombre=nombre, tipo=tipo_de(nombre), datos=datos))
    return adjuntos
