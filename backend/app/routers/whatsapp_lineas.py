"""WhatsApp lines and their familiar numbers (whatsapp-familiar-plan F3; owner L10: "una marca de familiar, y esos solo
los puede ver quién es el dueño de la línea"; L12: "el número es de la empresa"). Lines are configured with
`whatsapp.config` and always created inactive; familiar numbers are pre-loaded by the line's owner or config (config
sees them masked) and removed by the owner or config (by id); the owner marks his chats. Errors: `{detail}` or `{codigo, detail}`
at the root of the body."""

from __future__ import annotations

from dataclasses import asdict
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.whatsapp_lineas import (
    CargadoPorOut,
    DuenoOut,
    FamiliaresOut,
    FamiliarOut,
    LineaCambios,
    LineaIn,
    LineaOut,
    MarcaOut,
    NumerosIn,
    PrecargaOut,
)
from app.services import whatsapp_lineas as servicio
from app.services.cliente_contacto import ContactoError
from app.services.permisos_service import verificar_permiso
from app.services.whatsapp.live import publish_line_covers
from app.services.whatsapp_accesos import lector_de

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

VER = "whatsapp.ver"
CONFIG = "whatsapp.config"


def _rechazo(error: ContactoError) -> HTTPException:
    codigo = getattr(error, "codigo", None)
    cuerpo = {"codigo": codigo, "detail": str(error)} if codigo else {"detail": str(error)}
    # A dict without `code` passes the global handler as is: the body is `cuerpo` itself (W1's shape).
    return HTTPException(status_code=error.status, detail=cuerpo)


def _linea_out(linea: servicio.Linea) -> LineaOut:
    return LineaOut.model_validate(asdict(linea))


@router.get("/lineas", response_model=List[LineaOut])
def listar_lineas(_: Usuario = Depends(require_permiso(CONFIG)), db: Session = Depends(get_db)) -> List[LineaOut]:
    """Every line with its owner, whether it is active and how many familiar numbers it has."""
    return [_linea_out(x) for x in servicio.listar(db)]


@router.get("/lineas/duenios-posibles", response_model=List[DuenoOut])
def duenios_posibles(_: Usuario = Depends(require_permiso(CONFIG)), db: Session = Depends(get_db)) -> List[DuenoOut]:
    """The active users a line can belong to."""
    return [DuenoOut.model_validate(asdict(d)) for d in servicio.duenios_posibles(db)]


@router.post("/lineas", response_model=LineaOut, status_code=201)
def crear_linea(
    datos: LineaIn, usuario: Usuario = Depends(require_permiso(CONFIG)), db: Session = Depends(get_db)
) -> LineaOut:
    """Register a WAHA session as a line, always inactive (nothing is ingested yet). 409 `sesion_existente`."""
    try:
        return _linea_out(servicio.crear(db, usuario, datos.session, datos.label, datos.owner_usuario_id, datos.numero))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.patch("/lineas/{phone_id}", response_model=LineaOut)
def editar_linea(
    datos: LineaCambios,
    phone_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(CONFIG)),
    db: Session = Depends(get_db),
) -> LineaOut:
    """Change the label, the owner, the line's own number or `activa`. Activating a line without familiar numbers: 409 `sin_familiares`
    unless `confirmar_sin_familiares`."""
    cambios = datos.model_dump(include=datos.model_fields_set - {"confirmar_sin_familiares"})
    try:
        return _linea_out(servicio.editar(db, usuario, phone_id, cambios, datos.confirmar_sin_familiares))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.post("/lineas/{phone_id}/familiares", response_model=PrecargaOut)
def precargar_familiares(
    datos: NumerosIn,
    phone_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PrecargaOut:
    """Load familiar numbers (also before the line is active): the line's owner or `whatsapp.config`, else 403."""
    try:
        r = servicio.precargar(db, usuario, phone_id, datos.numeros, es_config=verificar_permiso(db, usuario, CONFIG))
    except ContactoError as error:
        raise _rechazo(error) from error
    publish_line_covers(db, phone_id)
    return PrecargaOut(**r)


@router.get("/lineas/{phone_id}/familiares", response_model=FamiliaresOut)
def listar_familiares(
    phone_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FamiliaresOut:
    """The line's familiar numbers: whole for its owner, only the last 4 digits for `whatsapp.config`; else 403."""
    try:
        items = servicio.familiares(db, usuario, phone_id, es_config=verificar_permiso(db, usuario, CONFIG))
    except ContactoError as error:
        raise _rechazo(error) from error
    return FamiliaresOut(
        total=len(items),
        items=[
            FamiliarOut(
                id=f.id,
                numero=f.numero,
                ultimos4=f.ultimos4,
                cargado_por=CargadoPorOut(nombre=f.cargado_por) if f.cargado_por else None,
                creado_en=f.creado_en,
                heredado=f.heredado,
            )
            for f in items
        ],
    )


@router.post("/lineas/{phone_id}/familiares/{familiar_id}/adoptar", response_model=MarcaOut)
def adoptar_familiar(
    phone_id: int = Path(..., ge=1),
    familiar_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarcaOut:
    """Adopt an inherited mark: the line's owner sees its chat from now on. Owner only (403); 409
    `duenio_autoasignado` when he appointed himself."""
    try:
        return MarcaOut(familiar=servicio.adoptar(db, usuario, phone_id, familiar_id))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.delete("/lineas/{phone_id}/familiares/{familiar_id}", status_code=204)
def borrar_familiar(
    phone_id: int = Path(..., ge=1),
    familiar_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Remove one familiar number, or release an inherited one (its chat becomes a normal chat): the line's owner or
    `whatsapp.config` (by id; it sees only the last 4 digits), else 403; 409 `duenio_autoasignado` for the owner's
    inherited mark when he appointed himself."""
    try:
        servicio.borrar(db, usuario, phone_id, familiar_id, es_config=verificar_permiso(db, usuario, CONFIG))
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=204)


def _marcar(db: Session, usuario: Usuario, chat_id: int, familiar: bool) -> MarcaOut:
    lector = lector_de(db, usuario)
    try:
        marca = MarcaOut(familiar=servicio.marcar(db, usuario, lector, chat_id, familiar))
    except ContactoError as error:
        raise _rechazo(error) from error
    publish_line_covers(db, servicio.line_of_chat(db, chat_id))  # who covers the line loses the chat at once
    return marca


@router.post("/chats/{chat_id}/familiar", response_model=MarcaOut)
def marcar_familiar(
    chat_id: int = Path(..., ge=1), usuario: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)
) -> MarcaOut:
    """Mark the chat as familiar: only the line's owner (404 for anyone else). 409 `chat_vinculado` or
    `linea_sin_duenio`. Idempotent."""
    return _marcar(db, usuario, chat_id, True)


@router.delete("/chats/{chat_id}/familiar", response_model=MarcaOut)
def desmarcar_familiar(
    chat_id: int = Path(..., ge=1), usuario: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)
) -> MarcaOut:
    """Unmark the chat: only the line's owner (404 for anyone else). Idempotent."""
    return _marcar(db, usuario, chat_id, False)
