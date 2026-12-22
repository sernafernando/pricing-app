"""A stored message's media for the WhatsApp inbox (WAHA bandeja B3b; owner L-owner-0412-1).

Pricing keeps only the media's metadata; the file comes from WAHA on demand (GET only, through `WahaClient`) and is
kept on disk under `WHATSAPP_MEDIA_DIR`. The least recently used files are evicted above `WHATSAPP_MEDIA_CACHE_MB`, and
a file above `WHATSAPP_MEDIA_MAX_MB` is refused. WhatsApp drops old media: when WAHA no longer has it, a marker
answers "ya no disponible" for a while without asking WAHA again.

The worker brings the media of new messages ahead of time (`prefetch`, handler `whatsapp.media_prefetch`; B3c), and
`app/scripts/whatsapp_media_backfill.py` does the same once for the last days.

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
from datetime import datetime
from pathlib import Path
from typing import Callable, ContextManager, Optional

import httpx
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp.waha_client import WahaClient, WahaError
from app.services.whatsapp_accesos import Lector
from app.services.whatsapp_bandeja import mensaje_con_media, mensajes_con_media_desde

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
# What the worker brings ahead of time (B3c); videos and stickers come only when someone opens them.
# WAHA GOWS stores protobuf Message field names (`*Message`, see `services/whatsapp/messages.py`); keep short names too.
PREVIOS = (
    "imageMessage",
    "documentMessage",
    "documentWithCaptionMessage",
    "audioMessage",
    "pttMessage",
    "image",
    "document",
    "audio",
    "ptt",
    "voice",
)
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


def tipo_base(mimetype: Optional[str]) -> str:
    """The bare media type ("image/jpeg" out of "image/jpeg; charset=..."), lower case."""
    return _base(mimetype)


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


def _vencido(carpeta: Path, clave: str) -> bool:
    """WhatsApp no longer had this file a short while ago (asked again after VENCIDO_POR)."""
    marca = carpeta / f"{clave}.vencido"
    try:
        return time.time() - marca.stat().st_mtime < VENCIDO_POR
    except FileNotFoundError:
        return False


def _grande(carpeta: Path, clave: str) -> bool:
    """The file was over the size limit (the marker keeps the limit then: a higher limit asks again)."""
    try:
        return int((carpeta / f"{clave}.grande").read_text()) >= settings.WHATSAPP_MEDIA_MAX_MB
    except (OSError, ValueError):
        return False


def _marcar_grande(carpeta: Path, clave: str) -> ContactoError:
    _escribir(carpeta / f"{clave}.grande", str(settings.WHATSAPP_MEDIA_MAX_MB).encode())
    return ContactoError(f"El archivo supera {settings.WHATSAPP_MEDIA_MAX_MB} MB y no se trae a Pricing", status=413)


def _descargar(session: str, jid: str, waha_id: str, carpeta: Path, clave: str) -> tuple[Path, str]:
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        raise ContactoError("WhatsApp no está configurado en este servidor", status=503)
    if _vencido(carpeta, clave):
        raise ContactoError("El archivo ya no está disponible en WhatsApp", status=410)
    if _grande(carpeta, clave):
        raise ContactoError(f"El archivo supera {settings.WHATSAPP_MEDIA_MAX_MB} MB y no se trae a Pricing", status=413)
    vencido = carpeta / f"{clave}.vencido"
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
            raise _marcar_grande(carpeta, clave) from None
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


def _traer(session: str, jid: str, waha_id: str, carpeta: Path, clave: str) -> tuple[Path, str]:
    """The cached file and its mimetype, fetched from WAHA when it is not cached."""
    datos = carpeta / clave
    mimetype = _tipo_guardado(datos, carpeta / f"{clave}.json")
    if mimetype is None or not _usar(datos):
        return _descargar(session, jid, waha_id, carpeta, clave)
    return datos, mimetype


def planificar_prefetch(
    session_factory: Callable[[], ContextManager[Session]],
    desde: datetime,
) -> dict[str, int]:
    """Read-only dry-run summary for `prefetch` since `desde`: counts pending, already cached, expired and oversized
    messages plus known bytes of pending ones. Never calls WAHA, never creates directories, never writes markers."""
    with session_factory() as db:
        filas = mensajes_con_media_desde(db, desde, PREVIOS)
    carpeta = Path(settings.WHATSAPP_MEDIA_DIR)
    existe = carpeta.exists()
    tope = settings.WHATSAPP_MEDIA_MAX_MB * MB
    r = {"pendientes": 0, "ya_estaban": 0, "vencidos": 0, "grandes": 0, "bytes_estimados": 0}
    for waha_id, _session, _jid, tamano in filas:
        clave = _clave(waha_id)
        if existe and _tipo_guardado(carpeta / clave, carpeta / f"{clave}.json") is not None:
            r["ya_estaban"] += 1
            continue
        if existe and _vencido(carpeta, clave):
            r["vencidos"] += 1
            continue
        if (existe and _grande(carpeta, clave)) or (tamano and tamano > tope):
            r["grandes"] += 1
            continue
        r["pendientes"] += 1
        r["bytes_estimados"] += tamano or 0
    return r


def prefetch(
    session_factory: Callable[[], ContextManager[Session]],
    desde: datetime,
    *,
    limite: int,
    pausa: float,
    dormir: Callable[[float], None] = time.sleep,
    should_stop: Callable[[], bool] = lambda: False,
    saltar: Optional[set[str]] = None,
) -> dict[str, int]:
    """Bring into the cache the media of the messages since `desde` (images, documents and audio of 1:1 chats on
    usable lines, never the test session), newest first, before WhatsApp drops them (B3c). At most `limite` WAHA
    requests, `pausa` seconds apart; stops when `should_stop()`. Cached files, files WhatsApp no longer has and files
    over the size limit (known size or marked) are not asked. `saltar` collects the ids tried (the backfill passes
    the same set chunk after chunk, so a failing file is tried once). Counts by outcome; never a message text."""
    with session_factory() as db:
        filas = mensajes_con_media_desde(db, desde, PREVIOS)
    carpeta = _directorio()
    tope = settings.WHATSAPP_MEDIA_MAX_MB * MB
    r = {"pedidos": 0, "traidos": 0, "ya_estaban": 0, "vencidos": 0, "grandes": 0, "errores": 0}
    for waha_id, session, jid, tamano in filas:
        if saltar is not None and waha_id in saltar:
            continue
        clave = _clave(waha_id)
        if _tipo_guardado(carpeta / clave, carpeta / f"{clave}.json") is not None:
            r["ya_estaban"] += 1
            continue
        if _vencido(carpeta, clave):
            r["vencidos"] += 1
            continue
        if _grande(carpeta, clave):
            r["grandes"] += 1
            continue
        if tamano and tamano > tope:
            _marcar_grande(carpeta, clave)
            r["grandes"] += 1
            continue
        if r["pedidos"] >= limite or should_stop():
            break
        if r["pedidos"]:
            dormir(pausa)
        r["pedidos"] += 1
        if saltar is not None:
            saltar.add(waha_id)
        try:
            _descargar(session, jid, waha_id, carpeta, clave)
            r["traidos"] += 1
        except ContactoError as error:
            r[{410: "vencidos", 413: "grandes"}.get(error.status, "errores")] += 1
    return r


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
    datos, mimetype = _traer(session, jid, waha_id, carpeta, clave)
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


def guardar(waha_id: str, datos: bytes, mimetype: str) -> None:
    """Put a file we just sent into the cache under its message's WhatsApp id, so the thread shows it (and a forward
    re-sends it) without asking WAHA. Same layout as a download: the bytes and their `{clave}.json`."""
    carpeta = _directorio()
    clave = _clave(waha_id)
    _escribir(carpeta / clave, datos)
    _escribir(carpeta / f"{clave}.json", json.dumps({"mimetype": mimetype}).encode())
    _expulsar(carpeta, settings.WHATSAPP_MEDIA_CACHE_MB * MB)


def contenido(session: str, jid: str, waha_id: str) -> tuple[bytes, str]:
    """A message's file bytes and mimetype for a forward: from the cache, else downloaded from WAHA once (410 when
    WhatsApp no longer has it, 413 above the size limit, 503 when WAHA fails). The caller checked who may read it."""
    carpeta = _directorio()
    clave = _clave(waha_id)
    datos, mimetype = _traer(session, jid, waha_id, carpeta, clave)
    try:
        return datos.read_bytes(), mimetype
    except FileNotFoundError:  # evicted between the lookup and the read: bring it again
        datos, mimetype = _descargar(session, jid, waha_id, carpeta, clave)
        return datos.read_bytes(), mimetype
