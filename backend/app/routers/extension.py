"""Router: download the ML Side Panel browser extension from Pricing (handoffs/extension-descarga-tarea.md S2-S3).

- `GET /extension/ml-sidepanel/version`: `{version}` of the extension this deploy serves (the extension compares it
  with its own and shows "Hay una versión nueva").
- `GET /extension/ml-sidepanel/descargar`: the extension zipped, `ml-sidepanel-<version>.zip`.

Any logged-in user: the extension is a tool of the Pricing screens, it holds no data.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.api.deps import get_current_user
from app.models.usuario import Usuario
from app.services import extension_descarga

router = APIRouter(prefix="/extension/ml-sidepanel", tags=["extension"])

_NO_DISPONIBLE = "La extensión no está disponible en este servidor"


class ExtensionVersion(BaseModel):
    version: str


@router.get("/version", response_model=ExtensionVersion)
def version(current_user: Usuario = Depends(get_current_user)) -> ExtensionVersion:
    """The version of the extension this deploy serves, read from its manifest."""
    try:
        return ExtensionVersion(version=extension_descarga.leer_version())
    except extension_descarga.ExtensionNoDisponible as exc:
        raise HTTPException(status_code=404, detail=_NO_DISPONIBLE) from exc


@router.get("/descargar", response_class=Response)
def descargar(current_user: Usuario = Depends(get_current_user)) -> Response:
    """The latest extension as a zip (its files at the root), cached per manifest version."""
    try:
        version_actual, contenido = extension_descarga.zip_actual()
    except extension_descarga.ExtensionNoDisponible as exc:
        raise HTTPException(status_code=404, detail=_NO_DISPONIBLE) from exc
    return Response(
        content=contenido,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{extension_descarga.nombre_zip(version_actual)}"',
            "Cache-Control": "no-store",
        },
    )
