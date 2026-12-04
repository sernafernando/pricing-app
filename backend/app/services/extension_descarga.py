"""The ML Side Panel browser extension as Pricing serves it (handoffs/extension-descarga-tarea.md S2-S3).

The extension's source lives in the repo under `extensions/ml-sidepanel/`; each deploy therefore serves its latest
version. Chrome does not auto-update an extension loaded outside the Web Store, so the users download this zip and the
extension compares its own version with the one read here.

The zip is built in memory, with the extension's files at its root (unzipped into a fixed folder, the folder is what
Chrome loads), without tests, screenshots or dotfiles. It is cached per manifest version: a release is a version
bump in the manifest (docs/RUNBOOKS.md), and only a bump rebuilds the zip.
"""

from __future__ import annotations

import json
import threading
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

# backend/app/services/extension_descarga.py -> the repo root is three levels above `app/`.
EXTENSION_DIR_REPO = Path(__file__).resolve().parents[3] / "extensions" / "ml-sidepanel"
EXTENSION_DIR = EXTENSION_DIR_REPO

NOMBRE = "ml-sidepanel"
# Top-level folders that are not part of the installed extension: its tests, review screenshots and what Chrome writes
# into an unpacked extension folder.
_EXCLUIDAS = {"tests", "screenshots", "_metadata", "node_modules"}
# A fixed timestamp: the same files give the same zip bytes.
_FECHA_ZIP = (2026, 1, 1, 0, 0, 0)

_cache: Dict[str, Tuple[str, bytes]] = {}
_lock = threading.Lock()


class ExtensionNoDisponible(Exception):
    """The extension folder or its manifest is missing on this server."""


def limpiar_cache() -> None:
    """Forget every cached zip (tests)."""
    with _lock:
        _cache.clear()


def leer_version(base: Optional[Path] = None) -> str:
    """The `version` of the extension's manifest."""
    manifest = (base or EXTENSION_DIR) / "manifest.json"
    try:
        version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError) as exc:
        raise ExtensionNoDisponible(str(manifest)) from exc
    if not isinstance(version, str) or not version:
        raise ExtensionNoDisponible(str(manifest))
    return version


def _archivos(base: Path) -> Iterator[Tuple[Path, str]]:
    """Each file of the extension with its path inside the zip, sorted, skipping excluded folders and dotfiles.

    Symlinks are never followed (a file link, or anything under a folder link): the zip holds only files that are
    really inside the extension folder.
    """
    raiz = base.resolve()
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base)
        if rel.parts[0] in _EXCLUIDAS or any(p.startswith(".") for p in rel.parts):
            continue
        if any((base / Path(*rel.parts[: i + 1])).is_symlink() for i in range(len(rel.parts))):
            continue
        if not path.is_file() or not path.resolve().is_relative_to(raiz):
            continue
        yield path, rel.as_posix()


def _zip(base: Path) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, nombre in _archivos(base):
            info = zipfile.ZipInfo(nombre, date_time=_FECHA_ZIP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    return buffer.getvalue()


def zip_actual() -> Tuple[str, bytes]:
    """`(version, zip bytes)` of the extension: rebuilt only when the manifest's version changes."""
    base = EXTENSION_DIR
    version = leer_version(base)
    clave = str(base)
    with _lock:
        cacheado = _cache.get(clave)
        if cacheado is not None and cacheado[0] == version:
            return cacheado
        contenido = _zip(base)
        _cache[clave] = (version, contenido)
        return version, contenido


def nombre_zip(version: str) -> str:
    return f"{NOMBRE}-{version}.zip"
