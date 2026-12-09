"""WhatsApp folders and flags, PR 1 (handoffs/whatsapp-carpetas-plan.md, owner L6-L8): each user's own folders (a chat
in at most one of them, else the inbox) and flags, personal or global. Everything needs `whatsapp.ver` and only touches
chats the user reads; global flags are created, edited and deleted only with `whatsapp.etiquetas_globales`."""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.models.whatsapp_carpetas import LARGO_NOMBRE
from app.services import whatsapp_carpetas as servicio
from app.services.cliente_contacto import ContactoError
from app.services.permisos_service import verificar_permiso
from app.services.whatsapp_accesos import Lector

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PERMISO = "whatsapp.ver"
TODAS_LINEAS = "whatsapp.ver_todas_lineas"
GLOBALES = "whatsapp.etiquetas_globales"

Nombre = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LARGO_NOMBRE)]
Color = Literal["rojo", "naranja", "amarillo", "verde", "azul", "violeta", "gris"]


class CarpetaIn(BaseModel):
    nombre: Nombre


class CarpetaCambio(BaseModel):
    nombre: Optional[Nombre] = None
    orden: Optional[int] = Field(None, ge=0, le=10_000)  # bounded: never an INTEGER overflow (500)


class CarpetaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    orden: int


class EtiquetaIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    nombre: Nombre
    color: Color
    global_: bool = Field(False, alias="global", description="Global: la ven todos (permiso de etiquetas globales)")


class EtiquetaCambio(BaseModel):
    nombre: Optional[Nombre] = None
    color: Optional[Color] = None


class EtiquetaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    nombre: str
    color: str
    global_: bool = Field(serialization_alias="global")


class MoverIn(BaseModel):
    carpeta_id: Optional[int] = Field(None, ge=1, description="Una carpeta propia; null = la bandeja de entrada")


class OrganizacionOut(BaseModel):
    carpeta_id: Optional[int]
    etiquetas: List[EtiquetaOut]


def _lector(db: Session, usuario: Usuario) -> Lector:
    return Lector(usuario.id, usuario.sm_id, verificar_permiso(db, usuario, TODAS_LINEAS))


def _rechazo(error: ContactoError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


def _etiqueta(e: servicio.Etiqueta) -> EtiquetaOut:
    return EtiquetaOut.model_validate(e)


@router.get("/carpetas", response_model=List[CarpetaOut])
def listar_carpetas(
    usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> List[CarpetaOut]:
    """My folders, in my order."""
    return [CarpetaOut.model_validate(c) for c in servicio.carpetas(db, usuario)]


@router.post("/carpetas", response_model=CarpetaOut, status_code=201)
def crear_carpeta(
    datos: CarpetaIn, usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> CarpetaOut:
    try:
        return CarpetaOut.model_validate(servicio.crear_carpeta(db, usuario, datos.nombre))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.put("/carpetas/{carpeta_id}", response_model=CarpetaOut)
def editar_carpeta(
    carpeta_id: int,
    datos: CarpetaCambio,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> CarpetaOut:
    try:
        carpeta = servicio.editar_carpeta(db, usuario, carpeta_id, datos.nombre, datos.orden)
    except ContactoError as error:
        raise _rechazo(error) from error
    return CarpetaOut.model_validate(carpeta)


@router.delete("/carpetas/{carpeta_id}", status_code=204)
def borrar_carpeta(
    carpeta_id: int, usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> Response:
    """Its chats go back to the inbox."""
    try:
        servicio.borrar_carpeta(db, usuario, carpeta_id)
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=204)


@router.put("/chats/{chat_id}/carpeta", response_model=OrganizacionOut)
def mover_chat(
    chat_id: int,
    datos: MoverIn,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> OrganizacionOut:
    """Move a chat I read into one of my folders, or back to the inbox; it changes only my view."""
    lector = _lector(db, usuario)
    try:
        servicio.mover(db, usuario, lector, chat_id, datos.carpeta_id)
        return _organizacion(db, usuario, lector, chat_id)
    except ContactoError as error:
        raise _rechazo(error) from error


@router.get("/etiquetas", response_model=List[EtiquetaOut], response_model_by_alias=True)
def listar_etiquetas(
    usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> List[EtiquetaOut]:
    """The global flags, then mine."""
    return [_etiqueta(e) for e in servicio.etiquetas(db, usuario)]


@router.post("/etiquetas", response_model=EtiquetaOut, status_code=201, response_model_by_alias=True)
def crear_etiqueta(
    datos: EtiquetaIn, usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> EtiquetaOut:
    """A personal flag for anyone with WhatsApp access; a global one only with `whatsapp.etiquetas_globales`."""
    try:
        etiqueta = servicio.crear_etiqueta(
            db, usuario, datos.nombre, datos.color, datos.global_, verificar_permiso(db, usuario, GLOBALES)
        )
    except ContactoError as error:
        raise _rechazo(error) from error
    return _etiqueta(etiqueta)


@router.put("/etiquetas/{etiqueta_id}", response_model=EtiquetaOut, response_model_by_alias=True)
def editar_etiqueta(
    etiqueta_id: int,
    datos: EtiquetaCambio,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> EtiquetaOut:
    try:
        etiqueta = servicio.editar_etiqueta(
            db, usuario, etiqueta_id, datos.nombre, datos.color, verificar_permiso(db, usuario, GLOBALES)
        )
    except ContactoError as error:
        raise _rechazo(error) from error
    return _etiqueta(etiqueta)


@router.delete("/etiquetas/{etiqueta_id}", status_code=204)
def borrar_etiqueta(
    etiqueta_id: int, usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> Response:
    """It comes off every chat it was on."""
    try:
        servicio.borrar_etiqueta(db, usuario, etiqueta_id, verificar_permiso(db, usuario, GLOBALES))
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=204)


@router.put("/chats/{chat_id}/etiquetas/{etiqueta_id}", response_model=OrganizacionOut)
def marcar_chat(
    chat_id: int,
    etiqueta_id: int,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> OrganizacionOut:
    """Put a global flag or one of mine on a chat I read (twice changes nothing)."""
    lector = _lector(db, usuario)
    try:
        servicio.marcar(db, usuario, lector, chat_id, etiqueta_id)
        return _organizacion(db, usuario, lector, chat_id)
    except ContactoError as error:
        raise _rechazo(error) from error


@router.delete("/chats/{chat_id}/etiquetas/{etiqueta_id}", status_code=204)
def desmarcar_chat(
    chat_id: int,
    etiqueta_id: int,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> Response:
    """Take a flag off; a global one, whoever reads the chat."""
    try:
        servicio.desmarcar(db, usuario, _lector(db, usuario), chat_id, etiqueta_id)
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=204)


def _organizacion(db: Session, usuario: Usuario, lector: Lector, chat_id: int) -> OrganizacionOut:
    carpeta_id, puestas = servicio.organizacion(db, usuario, lector, chat_id)
    return OrganizacionOut(carpeta_id=carpeta_id, etiquetas=[_etiqueta(e) for e in puestas])


@router.get("/chats/{chat_id}/organizacion", response_model=OrganizacionOut, response_model_by_alias=True)
def leer_organizacion(
    chat_id: int, usuario: Usuario = Depends(require_permiso(PERMISO)), db: Session = Depends(get_db)
) -> OrganizacionOut:
    """The chat's folder in my view and the flags on it I see."""
    try:
        return _organizacion(db, usuario, _lector(db, usuario), chat_id)
    except ContactoError as error:
        raise _rechazo(error) from error
