"""A stored message's media for the WhatsApp inbox (WAHA bandeja B3b; owner L-owner-0412-1).

Pricing keeps only the media's metadata; the file comes from WAHA on demand (GET only, through `WahaClient`) and is
kept on disk under `WHATSAPP_MEDIA_DIR`. The least recently used files are evicted above `WHATSAPP_MEDIA_CACHE_MB`, and
a file above `WHATSAPP_MEDIA_MAX_MB` is refused. WhatsApp drops old media: when WAHA no longer has it, a marker
answers "ya no disponible" for a while without asking WAHA again.

Who may read a message's media is exactly who may read the message (`whatsapp_bandeja.mensaje_con_media`): 404
otherwise, before WAHA is ever called. Types a browser could run (HTML, SVG, scripts) are served only as a download.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp.waha_client import WahaClient, WahaError
from app.services.whatsapp_accesos import Lector
from app.services.whatsapp_bandeja import mensaje_con_media

MB = 1024 * 1024
LADO_MINIATURA = 320
PIXELES_MAX = 40_000_000  # larger images get no thumbnail (decompression bombs)
VENCIDO_POR = 6 * 3600  # seconds a "no longer on WhatsApp" answer is kept before asking WAHA again
TIMEOUT = 30.0  # WAHA downloads the file from WhatsApp while we wait (downloadMedia=true)
# Shown in the browser (and openable in a new tab); anything else is a download as application/octet-stream.
EN_LINEA = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "video/mp4",
    "video/3gpp",
    "audio/ogg",
    "audio/mpeg",
    "audio/mp4",
    "audio/aac",
    "audio/amr",
    "application/pdf",
}
IMAGENES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
EXTENSIONES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "video/mp4": "mp4",
    "video/3gpp": "3gp",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/aac": "aac",
    "audio/amr": "amr",
    "application/pdf": "pdf",
}


@dataclass(frozen=True)
class Archivo:
    ruta: Path
    mimetype: str  # what the response declares: the media's own type, or application/octet-stream
    en_linea: bool
    nombre: str


def _transporte() -> Optional[httpx.BaseTransport]:
    """The HTTP transport for WAHA (tests swap it for a fake)."""
    return None


def _directorio() -> Path:
    carpeta = Path(settings.WHATSAPP_MEDIA_DIR)
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def _clave(waha_id: str) -> str:
    return hashlib.sha256(waha_id.encode()).hexdigest()


def _base(mimetype: Optional[str]) -> str:
    return (mimetype or "").split(";")[0].strip().lower()


def _usar(ruta: Path) -> bool:
    """Mark `ruta` as just read (least recently used goes by mtime); False when a concurrent eviction removed it."""
    try:
        os.utime(ruta)
    except FileNotFoundError:
        return False
    return True


def _escribir(destino: Path, datos: bytes) -> None:
    """Write `destino` atomically: a concurrent reader sees the whole file or none (unique temp per call)."""
    with tempfile.NamedTemporaryFile(dir=destino.parent, prefix=".escribiendo-", delete=False) as temporal:
        temporal.write(datos)
    try:
        os.replace(temporal.name, destino)
    finally:
        Path(temporal.name).unlink(missing_ok=True)


def _expulsar(carpeta: Path, tope: int) -> None:
    """Delete the least recently used files until the cache is under 90% of `tope` bytes. Runs after a new file
    lands (not on every read); files being written (hidden) are left alone."""
    archivos = []
    for ruta in carpeta.iterdir():
        if ruta.name.startswith("."):
            continue
        try:
            estado = ruta.stat()
        except FileNotFoundError:  # evicted or replaced by a concurrent request
            continue
        archivos.append((estado.st_mtime, estado.st_size, ruta))
    total = sum(tamano for _, tamano, _ in archivos)
    if total <= tope:
        return
    for _, tamano, ruta in sorted(archivos, key=lambda a: a[0]):
        ruta.unlink(missing_ok=True)
        total -= tamano
        if total <= tope * 0.9:
            return


def _descargar(session: str, jid: str, waha_id: str, carpeta: Path, clave: str) -> tuple[Path, str]:
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        raise ContactoError("WhatsApp no está configurado en este servidor", status=503)
    vencido = carpeta / f"{clave}.vencido"
    if vencido.exists() and time.time() - vencido.stat().st_mtime < VENCIDO_POR:
        raise ContactoError("El archivo ya no está disponible en WhatsApp", status=410)
    cliente = WahaClient(settings.WAHA_URL, settings.WAHA_API_KEY, transport=_transporte(), timeout=TIMEOUT)
    temporal = tempfile.NamedTemporaryFile(dir=carpeta, prefix=".bajando-", delete=False)
    try:
        with temporal:
            mimetype = cliente.message_media(
                session, jid, waha_id, temporal, max_bytes=settings.WHATSAPP_MEDIA_MAX_MB * MB
            )
        if mimetype is None:
            vencido.touch()
            raise ContactoError("El archivo ya no está disponible en WhatsApp", status=410)
        datos = carpeta / clave
        os.replace(temporal.name, datos)  # atomic: a concurrent reader sees the whole file or none
        _escribir(carpeta / f"{clave}.json", json.dumps({"mimetype": mimetype}).encode())
        _expulsar(carpeta, settings.WHATSAPP_MEDIA_CACHE_MB * MB)
        return datos, mimetype
    except WahaError as error:
        if error.kind == "TooLarge":
            raise ContactoError(
                f"El archivo supera {settings.WHATSAPP_MEDIA_MAX_MB} MB y no se trae a Pricing", status=413
            ) from None
        raise ContactoError("No se pudo traer el archivo de WhatsApp. Probá de nuevo.", status=503) from None
    finally:
        cliente.close()
        Path(temporal.name).unlink(missing_ok=True)


def _tipo_guardado(datos: Path, meta: Path) -> Optional[str]:
    """The cached file's mimetype, or None when it is not cached (or its metadata is unreadable: fetched again)."""
    if not datos.exists() or not meta.exists():
        return None
    try:
        return json.loads(meta.read_text())["mimetype"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _miniatura(datos: Path, destino: Path) -> Path:
    try:
        with Image.open(datos) as imagen:
            if imagen.width * imagen.height > PIXELES_MAX:
                raise ContactoError("La imagen es demasiado grande para una miniatura", status=415)
            imagen = ImageOps.exif_transpose(imagen)
            imagen.thumbnail((LADO_MINIATURA, LADO_MINIATURA))
            salida = io.BytesIO()
            imagen.convert("RGB").save(salida, format="JPEG", quality=75)
    except (OSError, Image.DecompressionBombError):
        raise ContactoError("La imagen no se puede mostrar", status=415) from None
    _escribir(destino, salida.getvalue())
    return destino


def archivo(db: Session, mensaje_id: int, lector: Lector, *, miniatura: bool = False) -> Archivo:
    """The media of message `mensaje_id` on disk (fetched from WAHA when not cached), or its thumbnail (a JPEG of at
    most 320 px, images only). 404 when the user may not read the message or it has no media; 410 when WhatsApp no
    longer has it; 413 above the size limit; 503 when WAHA fails."""
    encontrado = mensaje_con_media(db, mensaje_id, lector)
    if encontrado is None:
        raise ContactoError("Archivo no encontrado", status=404)
    mensaje, session, jid = encontrado
    waha_id = mensaje.waha_id
    # Give the connection back to the pool before WAHA (up to TIMEOUT per request, several thumbnails at once).
    db.close()
    carpeta = _directorio()
    clave = _clave(waha_id)
    datos = carpeta / clave
    meta = carpeta / f"{clave}.json"
    mimetype = _tipo_guardado(datos, meta)
    if mimetype is None or not _usar(datos):
        datos, mimetype = _descargar(session, jid, waha_id, carpeta, clave)
    base = _base(mimetype)
    if miniatura:
        if base not in IMAGENES:
            raise ContactoError("Este archivo no tiene miniatura", status=404)
        chica = carpeta / f"{clave}.mini.jpg"
        if not _usar(chica):
            _miniatura(datos, chica)
            _expulsar(carpeta, settings.WHATSAPP_MEDIA_CACHE_MB * MB)
        return Archivo(chica, "image/jpeg", True, f"whatsapp-{mensaje_id}-miniatura.jpg")
    en_linea = base in EN_LINEA
    extension = EXTENSIONES.get(base, "bin")
    return Archivo(
        datos, mimetype if en_linea else "application/octet-stream", en_linea, f"whatsapp-{mensaje_id}.{extension}"
    )
