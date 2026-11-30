"""Documents of a tactical's collection (cobranza): upload, list, open and delete (owner 2026-11-25, L46: "en la parte
de cobranza de sell in, hay que agregar la opción de poder subir la NC ya sea en imagen o pdf ... Directamente en todos
los modos un campo para subir documentos y listo").

Same storage pattern as the Compras attachments (`app.services.compras_adjuntos_service`): local files under a
settings root, a relative path in the row, the uploaded name sanitized by the same helper
(`app.utils.nombre_archivo`). Narrower on purpose:

- Only PDF, JPEG, PNG and WebP, told by the file's first bytes, never by its extension nor the client's content type.
  The stored `mime_type` is the detected one, so a file is always served as what it really is (never as HTML).
- The file on disk is `<tactical_id>/<uuid><ext>`: the uploaded name never reaches the path (no traversal), and the
  resolved path is checked to stay under the root before it is opened or deleted.
- An upload of several files is all or nothing: every file is checked before any is written.

The caller commits: `subir` flushes rows whose files are already on disk and returns their paths, so a failed commit
can remove them (`borrar_archivos`); `eliminar` deletes the row and returns the path to unlink after the commit.
"""

from __future__ import annotations

import unicodedata
import uuid
from pathlib import Path
from typing import Optional

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.models.tactical import TacticalCobranzaAdjunto
from app.utils.nombre_archivo import sanitize_filename

logger = get_logger("services.tacticals_adjuntos")

ARCHIVOS_POR_SUBIDA = 10
NOMBRE_MAX = 255

# The formats a collection document may be, by its first bytes: (mime type, extension on disk).
PDF = ("application/pdf", ".pdf")
JPEG = ("image/jpeg", ".jpg")
PNG = ("image/png", ".png")
WEBP = ("image/webp", ".webp")


class AdjuntoInvalido(ValueError):
    """A file refused before anything is stored: its Spanish message is the 422's."""


def formato_de(contenido: bytes) -> Optional[tuple[str, str]]:
    """The file's (mime type, extension) told by its content, or None when it is not a PDF or an image."""
    if contenido.startswith(b"%PDF-"):
        return PDF
    if contenido.startswith(b"\xff\xd8\xff"):
        return JPEG
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if len(contenido) >= 12 and contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return WEBP
    return None


def nombre_seguro(nombre: Optional[str]) -> str:
    """The uploaded name to show and download as: no folders (the Compras helper), no control characters, at most
    `NOMBRE_MAX` characters keeping its extension."""
    base = sanitize_filename(nombre or "archivo")
    base = "".join(c for c in base if unicodedata.category(c)[0] != "C").strip() or "archivo"
    if len(base) > NOMBRE_MAX:
        raiz, punto, ext = base.rpartition(".")
        ext = f".{ext}" if punto and len(ext) <= 10 else ""
        base = base[: NOMBRE_MAX - len(ext)] + ext
    return base


def _raiz() -> Path:
    return Path(settings.TACTICALS_UPLOADS_DIR).resolve()


def ruta_de(adjunto: TacticalCobranzaAdjunto) -> Path:
    """The file's absolute path; an `AdjuntoInvalido` when the stored path would leave the root."""
    raiz = _raiz()
    ruta = (raiz / adjunto.path_archivo).resolve()
    if not ruta.is_relative_to(raiz):
        raise AdjuntoInvalido(f"El documento {adjunto.id} tiene una ruta inválida")
    return ruta


def _leer(archivo: UploadFile) -> tuple[str, bytes, tuple[str, str]]:
    nombre = nombre_seguro(archivo.filename)
    maximo = settings.TACTICALS_MAX_FILE_SIZE_MB * 1024 * 1024
    contenido = archivo.file.read(maximo + 1)  # sync: the endpoint runs in the threadpool
    if not contenido:
        raise AdjuntoInvalido(f"«{nombre}» está vacío")
    if len(contenido) > maximo:
        raise AdjuntoInvalido(f"«{nombre}» pesa más de {settings.TACTICALS_MAX_FILE_SIZE_MB} MB")
    formato = formato_de(contenido)
    if formato is None:
        raise AdjuntoInvalido(f"«{nombre}» no es una imagen (JPG, PNG, WebP) ni un PDF")
    return nombre, contenido, formato


def subir(
    db: Session, tactical_id: int, archivos: list[UploadFile], usuario_id: int
) -> tuple[list[TacticalCobranzaAdjunto], list[Path]]:
    """Check every file, then write them and add their rows (flushed, not committed). Returns the rows and the paths
    written. An `AdjuntoInvalido` before anything is written when any file is refused."""
    if not archivos:
        raise AdjuntoInvalido("No llegó ningún archivo")
    if len(archivos) > ARCHIVOS_POR_SUBIDA:
        raise AdjuntoInvalido(f"Se suben hasta {ARCHIVOS_POR_SUBIDA} archivos a la vez")
    leidos = [_leer(archivo) for archivo in archivos]

    carpeta = _raiz() / str(int(tactical_id))
    carpeta.mkdir(parents=True, exist_ok=True)
    adjuntos: list[TacticalCobranzaAdjunto] = []
    escritos: list[Path] = []
    try:
        for nombre, contenido, (mime, ext) in leidos:
            relativa = f"{int(tactical_id)}/{uuid.uuid4().hex}{ext}"
            ruta = _raiz() / relativa
            with open(ruta, "xb") as destino:
                destino.write(contenido)
            escritos.append(ruta)
            adjunto = TacticalCobranzaAdjunto(
                tactical_id=tactical_id,
                nombre_archivo=nombre,
                path_archivo=relativa,
                mime_type=mime,
                tamano_bytes=len(contenido),
                subido_por_id=usuario_id,
            )
            db.add(adjunto)
            adjuntos.append(adjunto)
        db.flush()
    except Exception:
        borrar_archivos(escritos)
        raise
    logger.info("tacticals_adjuntos: tactical=%s subidos=%s usuario=%s", tactical_id, len(adjuntos), usuario_id)
    return adjuntos, escritos


def listar(db: Session, tactical_id: int) -> list[TacticalCobranzaAdjunto]:
    """The tactical's documents, oldest first (the order they were uploaded in)."""
    return (
        db.query(TacticalCobranzaAdjunto)
        .filter(TacticalCobranzaAdjunto.tactical_id == tactical_id)
        .order_by(TacticalCobranzaAdjunto.created_at, TacticalCobranzaAdjunto.id)
        .all()
    )


def obtener(db: Session, tactical_id: int, adjunto_id: int) -> Optional[TacticalCobranzaAdjunto]:
    """The document, only when it belongs to that tactical (another tactical's id is None: a 404)."""
    return (
        db.query(TacticalCobranzaAdjunto)
        .filter(TacticalCobranzaAdjunto.id == adjunto_id, TacticalCobranzaAdjunto.tactical_id == tactical_id)
        .first()
    )


def eliminar(db: Session, adjunto: TacticalCobranzaAdjunto) -> Optional[Path]:
    """Delete the row (flushed, not committed); returns the file to unlink once committed (None if its path is bad)."""
    try:
        ruta: Optional[Path] = ruta_de(adjunto)
    except AdjuntoInvalido:
        logger.warning("tacticals_adjuntos: ruta inválida id=%s path=%r", adjunto.id, adjunto.path_archivo)
        ruta = None
    db.delete(adjunto)
    db.flush()
    return ruta


def borrar_archivos(rutas: list[Path]) -> None:
    """Remove files from disk; a missing or locked one is logged, never raised (the rows are what count)."""
    for ruta in rutas:
        try:
            ruta.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("tacticals_adjuntos: no se pudo borrar %s: %s", ruta, exc)
