"""Uploaded file names, safe to store and show: shared by the Compras attachments and the tactical collection
documents."""

import os


def sanitize_filename(name: str) -> str:
    """Quita path components y chars peligrosos. Mantiene espacios y unicode."""
    base = os.path.basename(name or "archivo")
    # Bloqueo defensivo de `..` en windows rutas con `\`
    base = base.replace("\\", "_").replace("/", "_")
    return base or "archivo"
