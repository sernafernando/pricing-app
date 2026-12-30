"""Link WhatsApp chat numbers to GBP customers and keep each chat's state (WAHA stage 1 PR3; owner L13, L15, L17,
L19). Linker A searches the unlinked numbers from a customer; linker B ("Números para vincular") lists them per state
and the customer is found through `GET /api/whatsapp/clientes` (same search as the Clientes list, without widening
access to it). Permission `whatsapp.vincular`; every change audited. The internal numbers list (our staff and areas,
owner L18/L19) is edited with `whatsapp.config`, which alone also reaches the Internos tab. Read-only toward WhatsApp."""

from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_permiso
from app.core.exceptions import ErrorCode, api_error
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.cliente_contacto import datos_out
from app.schemas.whatsapp_vinculos import (
    ClienteBuscadoOut,
    ClienteSugeridoOut,
    EstadoIn,
    InternoEditar,
    InternoIn,
    InternoOut,
    MarcarInternoIn,
    NumeroListaOut,
    NumeroOut,
    NumerosListaOut,
    SugerenciasAltaOut,
    VincularIn,
    VinculoOut,
    interno_out,
    numero_out,
)
from app.services import clientes_alta_pendiente, whatsapp_accesos, whatsapp_alta, whatsapp_bandeja, whatsapp_internos
from app.services import whatsapp_vinculos as servicio
from app.services.permisos_service import verificar_permiso
from app.services import cliente_contacto
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp import live

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PERMISO = "whatsapp.vincular"
PERMISO_CONFIG = "whatsapp.config"
PERMISO_VER = "whatsapp.ver"


def _rechazo(error: ContactoError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


def _respuesta(db: Session, chat_id: int, usuario_id: int) -> NumeroOut:
    try:
        return numero_out(servicio.numero(db, chat_id, usuario_id=usuario_id))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.get("/numeros", response_model=List[NumeroOut])
def buscar_numeros(
    q: Optional[str] = Query(None, max_length=100, description="Dígitos del número o nombre de WhatsApp"),
    limit: int = Query(20, ge=1, le=50),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> List[NumeroOut]:
    """Linker A: the numbers of pending and prospect chats (never linked, discarded or internal ones), newest first.
    `q` with letters searches the WhatsApp contact name (accents ignored); otherwise its digits, Argentine prefixes
    dropped."""
    return [numero_out(n) for n in servicio.buscar_numeros(db, q, limit, usuario_id=usuario.id)]


@router.get("/clientes", response_model=List[ClienteBuscadoOut])
def buscar_clientes(
    q: str = Query(..., min_length=2, max_length=100, description="DNI, CUIT, nombre, dirección o código del cliente"),
    limit: int = Query(10, ge=1, le=50),
    _: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> List[ClienteBuscadoOut]:
    """Linker B's customer search, with the Clientes list search (`clientes_busqueda`). It lives here so linking needs
    only `whatsapp.vincular` and answers only what the picker shows; `/api/clientes` keeps its own access."""
    return [
        ClienteBuscadoOut.model_validate(c, from_attributes=True)
        for c in servicio.buscar_clientes(db, q.strip(), limit)
    ]


@router.get("/numeros-para-vincular", response_model=NumerosListaOut)
def listar_numeros(
    estado: Literal["pendiente", "prospecto", "no_cliente", "interno"] = Query("pendiente"),
    q: Optional[str] = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(require_algun_permiso([PERMISO, PERMISO_CONFIG])),
    db: Session = Depends(get_db),
) -> NumerosListaOut:
    """Linker B: the chat numbers of one tab (Pendientes, Prospectos, Descartados, Internos), newest first, with the
    count of every tab. The Internos tab also lists the names offered as "¿interno?". With `whatsapp.config` alone
    only the Internos tab (and only its count) is answered."""
    solo_internos = not verificar_permiso(db, usuario, PERMISO)
    if solo_internos and estado != "interno":
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Requiere permiso: {PERMISO}")
    items, total, conteos = servicio.listar_numeros(db, estado, q, limit, offset, usuario_id=usuario.id)
    if solo_internos:
        conteos = {"interno": conteos["interno"]}
    return NumerosListaOut(items=[numero_out(n, NumeroListaOut) for n in items], total=total, conteos=conteos)


@router.get("/chats/{chat_id}/suggested-customers", response_model=List[ClienteSugeridoOut])
def clientes_sugeridos(
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> List[ClienteSugeridoOut]:
    """The existing customers this chat's number may be, for both linkers to show before any search: by the number, or
    by a CUIT or DNI the customer wrote, which is looked for only in the chats this user may read. Links nothing. 404
    for an unknown chat or another owner's familiar chat."""
    try:
        return [ClienteSugeridoOut.model_validate(c) for c in whatsapp_alta.clientes_sugeridos(db, chat_id, user)]
    except ContactoError as error:
        raise _rechazo(error) from error


@router.get("/chats/{chat_id}/alta", response_model=SugerenciasAltaOut)
def sugerencias_alta(
    chat_id: int = Path(..., ge=1),
    _: Usuario = Depends(require_permiso(PERMISO)),
    user: Usuario = Depends(require_permiso(PERMISO_VER)),
    db: Session = Depends(get_db),
) -> SugerenciasAltaOut:
    """What the chat offers to "Crear cliente". It reads messages: `whatsapp.ver` too, and 404 when the chat is not the
    user's to read, as its messages are."""
    try:
        chat, _otros = whatsapp_bandeja.chat(db, chat_id, whatsapp_accesos.lector_de(db, user))
    except ContactoError as error:
        raise _rechazo(error) from error
    return SugerenciasAltaOut.model_validate(
        {
            **whatsapp_alta.sugerencias(db, chat_id, chat.telefono),
            "alta_pendiente": clientes_alta_pendiente.del_chat(db, chat_id),
        }
    )


@router.post("/chats/{chat_id}/vincular", response_model=VinculoOut)
def vincular(
    datos: VincularIn,
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> VinculoOut:
    """Link the chat's number to a GBP customer; its phone is kept as the customer's contact (source whatsapp) when
    the customer lacks it. Answers the chat and the customer's effective contact data. 409 when already linked,
    internal or changed meanwhile, `{codigo: chat_familiar}` for a familiar chat; 404 for an unknown chat or
    customer, or another owner's familiar chat."""
    try:
        cliente, linked = servicio.vincular(db, chat_id, datos.cust_id, user.id)
        cliente_contacto.para_usuario(db, [cliente], user)
    except servicio.ChatFamiliar as error:
        # `{codigo, detail}` at the root (W1's shape): a dict without `code` passes the global handler as is.
        raise HTTPException(status_code=409, detail={"codigo": error.codigo, "detail": str(error)}) from error
    except ContactoError as error:
        raise _rechazo(error) from error
    salida = VinculoOut(numero=_respuesta(db, chat_id, user.id), cliente=datos_out(cliente))
    live.publish_assigned(db, linked)  # the number's chats on our other lines too, with their own readers
    return salida


@router.delete("/chats/{chat_id}/vinculo", response_model=NumeroOut)
def desvincular(
    chat_id: int = Path(..., ge=1),
    quitar_contacto: bool = Query(False),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> NumeroOut:
    """Unlink the chat: back to pending (the customer keeps the phone as a contact). With `quitar_contacto` (the
    "Deshacer" right after linking), the contact that this link added is removed too, never one the customer already
    had. 409 when not linked."""
    try:
        unlinked = servicio.desvincular(db, chat_id, user.id, quitar_contacto=quitar_contacto)
    except ContactoError as error:
        raise _rechazo(error) from error
    live.publish_assigned(db, unlinked)
    return _respuesta(db, chat_id, user.id)


@router.put("/chats/{chat_id}/estado", response_model=NumeroOut)
def cambiar_estado(
    datos: EstadoIn,
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> NumeroOut:
    """Mark the chat pending, prospect or not a customer ("Descartar"), with an optional note. 409 when linked
    (unlink first), internal (removed from Internos instead), already in that state or changed meanwhile,
    `{codigo: chat_familiar}` for a familiar chat."""
    try:
        servicio.cambiar_estado(db, chat_id, datos.estado, datos.nota, user.id)
    except servicio.ChatFamiliar as error:
        raise HTTPException(status_code=409, detail={"codigo": error.codigo, "detail": str(error)}) from error
    except ContactoError as error:
        raise _rechazo(error) from error
    return _respuesta(db, chat_id, user.id)


@router.get("/internos", response_model=List[InternoOut])
def listar_internos(
    _: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> List[InternoOut]:
    """The internal numbers (our staff and areas), by label. Their chats are never linked to customers."""
    return [interno_out(f) for f in whatsapp_internos.listar(db)]


@router.post("/internos", response_model=InternoOut, status_code=status.HTTP_201_CREATED)
def agregar_interno(
    datos: InternoIn,
    user: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> InternoOut:
    """Add an internal number (any format; kept as comparable digits). 409 when it is already in the list."""
    try:
        return interno_out(whatsapp_internos.agregar(db, datos.telefono, datos.etiqueta, user.id))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.patch("/internos/{interno_id}", response_model=InternoOut)
def editar_interno(
    datos: InternoEditar,
    interno_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> InternoOut:
    """Change an internal number's label."""
    try:
        return interno_out(whatsapp_internos.editar(db, interno_id, datos.etiqueta, user.id))
    except ContactoError as error:
        raise _rechazo(error) from error


@router.delete("/internos/{interno_id}", status_code=status.HTTP_204_NO_CONTENT)
def quitar_interno(
    interno_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> Response:
    """Remove an internal number: its chats return to their own state."""
    try:
        whatsapp_internos.quitar(db, interno_id, user.id)
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/chats/{chat_id}/interno", response_model=InternoOut, status_code=status.HTTP_201_CREATED)
def marcar_interno(
    datos: MarcarInternoIn,
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> InternoOut:
    """ "Marcar como interno": add the chat's number to the internal list (label: the WhatsApp contact name unless
    given). 409 when it is already internal. A familiar chat is a 404 for anyone but its line's owner and a 409 for
    the owner (familiar plan #21)."""
    try:
        return interno_out(whatsapp_internos.marcar_chat(db, chat_id, datos.etiqueta, user.id))
    except ContactoError as error:
        raise _rechazo(error) from error
