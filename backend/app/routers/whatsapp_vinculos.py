"""Link WhatsApp chat numbers to GBP customers and keep each chat's state (WAHA stage 1 PR3; owner L13, L15, L17,
L19). Linker A searches the unlinked numbers from a customer; linker B ("Números para vincular") lists them per state
and the customer is found through `GET /api/clientes?search=`. Permission `whatsapp.vincular`; every change audited.
Read-only toward WhatsApp."""

from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.cliente_contacto import datos_out
from app.schemas.whatsapp_vinculos import (
    EstadoIn,
    NumeroListaOut,
    NumeroOut,
    NumerosListaOut,
    VincularIn,
    VinculoOut,
    numero_out,
)
from app.services import cliente_contacto
from app.services import whatsapp_vinculos as servicio
from app.services.cliente_contacto import ContactoError

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PERMISO = "whatsapp.vincular"


def _rechazo(error: ContactoError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


def _respuesta(db: Session, chat_id: int) -> NumeroOut:
    try:
        return numero_out(servicio.numero(db, chat_id))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.get("/numeros", response_model=List[NumeroOut])
def buscar_numeros(
    q: Optional[str] = Query(None, max_length=100, description="Dígitos del número o nombre de WhatsApp"),
    limit: int = Query(20, ge=1, le=50),
    _: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> List[NumeroOut]:
    """Linker A: the numbers of pending and prospect chats (never linked, discarded or internal ones), newest first.
    `q` with letters searches the WhatsApp contact name (accents ignored); otherwise its digits, Argentine prefixes
    dropped."""
    return [numero_out(n) for n in servicio.buscar_numeros(db, q, limit)]


@router.get("/numeros-para-vincular", response_model=NumerosListaOut)
def listar_numeros(
    estado: Literal["pendiente", "prospecto", "no_cliente", "interno"] = Query("pendiente"),
    q: Optional[str] = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> NumerosListaOut:
    """Linker B: the chat numbers of one tab (Pendientes, Prospectos, Descartados, Internos), newest first, with the
    count of every tab. The Internos tab also lists the names offered as "¿interno?"."""
    items, total, conteos = servicio.listar_numeros(db, estado, q, limit, offset)
    return NumerosListaOut(items=[numero_out(n, NumeroListaOut) for n in items], total=total, conteos=conteos)


@router.post("/chats/{chat_id}/vincular", response_model=VinculoOut)
def vincular(
    datos: VincularIn,
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> VinculoOut:
    """Link the chat's number to a GBP customer; its phone is kept as the customer's contact (source whatsapp) when
    the customer lacks it. Answers the chat and the customer's effective contact data. 409 when already linked,
    internal or changed meanwhile; 404 for an unknown chat or customer."""
    try:
        servicio.vincular(db, chat_id, datos.cust_id, user.id)
    except ContactoError as error:
        raise _rechazo(error) from error
    cliente = cliente_contacto.datos_clientes(db, [datos.cust_id]).get(datos.cust_id)
    if cliente is None:  # gone from the company 1 mirror since the link
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente no encontrado")
    return VinculoOut(numero=_respuesta(db, chat_id), cliente=datos_out(cliente))


@router.delete("/chats/{chat_id}/vinculo", response_model=NumeroOut)
def desvincular(
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> NumeroOut:
    """Unlink the chat: back to pending (the customer keeps the phone as a contact). 409 when not linked."""
    try:
        servicio.desvincular(db, chat_id, user.id)
    except ContactoError as error:
        raise _rechazo(error) from error
    return _respuesta(db, chat_id)


@router.put("/chats/{chat_id}/estado", response_model=NumeroOut)
def cambiar_estado(
    datos: EstadoIn,
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> NumeroOut:
    """Mark the chat pending, prospect or not a customer ("Descartar"), with an optional note. 409 when linked
    (unlink first), internal (removed from Internos instead), already in that state or changed meanwhile."""
    try:
        servicio.cambiar_estado(db, chat_id, datos.estado, datos.nota, user.id)
    except ContactoError as error:
        raise _rechazo(error) from error
    return _respuesta(db, chat_id)
