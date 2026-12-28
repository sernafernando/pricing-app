"""Link a line's phone from Pricing (owner 28/12). Shared lines: whoever has `whatsapp.ver`; a seller's: its owner or
`whatsapp.config`. The answer with the QR is `no-store` and goes only to who asked. Errors: `{detail}` or
`{codigo, detail}` at the root of the body, as the lines' endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.usuario import Usuario
from app.routers.whatsapp_lineas import CONFIG, VER, _rechazo
from app.schemas.whatsapp_vinculacion import LineaVinculableOut, PasoOut, VincularIn
from app.services.cliente_contacto import ContactoError
from app.services.permisos_service import verificar_permiso
from app.services.whatsapp import vinculacion as servicio

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _permisos(usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, bool]:
    permisos = {"ve": verificar_permiso(db, usuario, VER), "es_config": verificar_permiso(db, usuario, CONFIG)}
    if not any(permisos.values()):
        raise HTTPException(status_code=403, detail="No tenés permiso para usar WhatsApp")
    return permisos


def _responder(accion: Callable[..., servicio.Paso], response: Response, *args: Any, **kwargs: Any) -> PasoOut:
    try:
        paso = accion(*args, **kwargs)
    except ContactoError as error:
        raise _rechazo(error) from error
    response.headers.update(_NO_STORE)
    return PasoOut(**asdict(paso))


@router.get("/vinculacion", response_model=List[LineaVinculableOut])
def listar_vinculables(
    response: Response,
    permisos: dict[str, bool] = Depends(_permisos),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[LineaVinculableOut]:
    """The active lines this user may link and the state of each one's phone. A wrong phone scanned with a QR
    shown in the last minutes, in a window already closed, is logged out here."""
    response.headers.update(_NO_STORE)
    return [LineaVinculableOut(**asdict(x)) for x in servicio.lineas(db, usuario, **permisos)]


@router.post("/lineas/{phone_id}/vinculacion", response_model=PasoOut)
def iniciar_vinculacion(
    response: Response,
    phone_id: int = Path(..., ge=1),
    datos: Optional[VincularIn] = Body(None),
    permisos: dict[str, bool] = Depends(_permisos),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PasoOut:
    """Start linking: 409 while somebody else is at it. A line without its number needs `numero`. A
    connected line is never touched. 409 codes: `falta_numero`, none written nor given; `numero_existente`, the one
    given is another line's; `numero_escrito`, the line already has a different one; `numero_repetido`, the one already
    written is also another line's."""
    return _responder(
        servicio.iniciar, response, db, usuario, phone_id, numero=datos.numero if datos else None, **permisos
    )


@router.post("/lineas/{phone_id}/vinculacion/paso", response_model=PasoOut)
def paso_vinculacion(
    response: Response,
    phone_id: int = Path(..., ge=1),
    permisos: dict[str, bool] = Depends(_permisos),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PasoOut:
    """What happened since: the current QR, linked, expired, or another number (which is logged out)."""
    return _responder(servicio.paso, response, db, usuario, phone_id, **permisos)


@router.delete("/lineas/{phone_id}/vinculacion", status_code=204)
def cancelar_vinculacion(
    phone_id: int = Path(..., ge=1),
    permisos: dict[str, bool] = Depends(_permisos),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Close the attempt and free the line for somebody else. Idempotent."""
    try:
        servicio.cancelar(db, usuario, phone_id, **permisos)
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=204)
