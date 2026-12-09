"""The WhatsApp inbox (WAHA bandeja B1; owner L7 Q3 "por ahora ponelo con un permiso", L9, L20-L21): the chats the
reconcile stored, for users with `whatsapp.ver`, limited to the lines each one may read (B1b, owner L-owner-0312-2/4:
`services/whatsapp_accesos`), plus the read-only customer grants. The only send is `POST /chats/{id}/mensajes` (W1),
from the chat's own line, through `services/whatsapp/envios`."""

from __future__ import annotations

from dataclasses import asdict
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.cliente_contacto import datos_out
from app.schemas.whatsapp_bandeja import (
    AccesoIn,
    AccesoOut,
    ChatDetalleOut,
    ChatsDeClientesIn,
    ChatsDeClientesOut,
    ChatsListaOut,
    ConteosOut,
    EnvioIn,
    EnvioOut,
    LineaOut,
    MensajeOut,
    MensajesOut,
    chat_out,
)
from app.services import cliente_contacto
from app.services import whatsapp_bandeja as servicio
from app.services import whatsapp_accesos as accesos
from app.services import whatsapp_media
from app.services.whatsapp import envios
from app.services.cliente_contacto import ContactoError
from app.services.permisos_service import verificar_permiso

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PERMISO = "whatsapp.ver"
TODAS_LINEAS = "whatsapp.ver_todas_lineas"
CONFIG = "whatsapp.config"
RESPONDER = "whatsapp.responder"


def _lector(db: Session, usuario: Usuario) -> accesos.Lector:
    return accesos.Lector(usuario.id, usuario.sm_id, verificar_permiso(db, usuario, TODAS_LINEAS))


def _rechazo(error: ContactoError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/chats", response_model=ChatsListaOut)
def listar_chats(
    phone_id: Optional[int] = Query(None, ge=1, description="La línea (teléfono de WhatsApp); vacío = todas"),
    filtro: Optional[servicio.Filtro] = Query(None, description="mios, sin_responder, por_vincular o internos"),
    q: Optional[str] = Query(None, max_length=100, description="Nombre o número de WhatsApp, o el cliente vinculado"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatsListaOut:
    """The inbox's chats, newest message first, with the count of every filter on the line and the active lines.
    `mios`: chats whose effective vendedor (the linked customer's, else the phone's owner) is the user's GBP
    vendedor."""
    items, total, conteos, lineas = servicio.listar_chats(
        db,
        phone_id=phone_id,
        filtro=filtro,
        q=q,
        lector=_lector(db, usuario),
        limit=limit,
        offset=offset,
    )
    return ChatsListaOut(
        items=[chat_out(c) for c in items],
        total=total,
        conteos=ConteosOut(**conteos),
        lineas=[LineaOut(phone_id=x.phone_id, linea=x.linea) for x in lineas],
    )


@router.post("/chats/de-clientes", response_model=ChatsDeClientesOut)
def chats_de_clientes(
    datos: ChatsDeClientesIn,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatsDeClientesOut:
    """Read-only: each customer's newest inbox chat the user may read (`whatsapp.ver`, same lines as the list), for
    the Métricas por fuera "Clientes" ranking's WhatsApp link. A POST only to carry a long list of customers."""
    return ChatsDeClientesOut(chats=servicio.chats_de_clientes(db, datos.cust_ids, _lector(db, usuario)))


@router.get("/chats/{chat_id}", response_model=ChatDetalleOut)
def ver_chat(
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatDetalleOut:
    """One inbox chat with the linked customer's effective contacts and vendedor, and the customer's other chats."""
    try:
        actual, otros = servicio.chat(db, chat_id, _lector(db, usuario))
    except ContactoError as error:
        raise _rechazo(error) from error
    datos = cliente_contacto.datos_clientes(db, [actual.cust_id]).get(actual.cust_id) if actual.cust_id else None
    return ChatDetalleOut(
        chat=chat_out(actual),
        cliente=datos_out(datos) if datos else None,
        otros_chats=[chat_out(c) for c in otros],
    )


@router.get("/mensajes/{mensaje_id}/media", response_class=FileResponse)
def ver_media(
    mensaje_id: int = Path(..., ge=1),
    miniatura: bool = Query(False, description="Una miniatura JPEG de hasta 320 px (solo imágenes)"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> FileResponse:
    """A message's photo, video, audio or document (B3b), from WAHA the first time and then from the disk cache. Same
    visibility as the chat's messages: 404 otherwise. 410 when WhatsApp no longer has it, 413 above the size limit,
    503 when WAHA fails. Types a browser could run are only downloaded (application/octet-stream)."""
    try:
        a = whatsapp_media.archivo(db, mensaje_id, _lector(db, usuario), miniatura=miniatura)
    except ContactoError as error:
        raise _rechazo(error) from error
    return FileResponse(
        a.ruta,
        media_type=a.mimetype,
        filename=a.nombre,
        content_disposition_type="inline" if a.en_linea else "attachment",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.get("/chats/{chat_id}/mensajes", response_model=MensajesOut)
def ver_mensajes(
    chat_id: int = Path(..., ge=1),
    antes_de: Optional[int] = Query(None, ge=1, description="Id del mensaje: trae los anteriores a él"),
    limit: int = Query(50, ge=1, le=200),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> MensajesOut:
    """A page of the chat's stored messages, oldest first (the newest page without `antes_de`)."""
    try:
        items, hay_mas = servicio.mensajes(db, chat_id, _lector(db, usuario), antes_de=antes_de, limit=limit)
    except ContactoError as error:
        raise _rechazo(error) from error
    return MensajesOut(items=[MensajeOut.model_validate(asdict(m)) for m in items], hay_mas=hay_mas)


@router.post("/chats/{chat_id}/mensajes", response_model=EnvioOut)
def enviar_mensaje(
    datos: EnvioIn,
    chat_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(RESPONDER)),
    db: Session = Depends(get_db),
) -> EnvioOut:
    """Send a text from the line that received the chat, to the chat (W1). Only on the shared line or the user's
    own line; never the `test` session nor an inactive phone (403). The same `client_id` again returns the first
    result without sending. 502 when WAHA fails: no message is stored (the send is marked `error` and the same
    `client_id` may retry; `incierto` after a timeout, never resent by itself). 503 when WAHA is not configured."""
    try:
        r = envios.enviar_texto(db, usuario, chat_id, datos.texto, datos.client_id)
    except ContactoError as error:
        raise _rechazo(error) from error
    return EnvioOut(**asdict(r))


@router.get("/accesos", response_model=List[AccesoOut])
def listar_accesos(
    cust_id: Optional[int] = Query(None, ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> List[AccesoOut]:
    """Live read-only customer grants: all with `whatsapp.config`; else those on the user's own line and his own."""
    items = accesos.listar(db, usuario, es_config=verificar_permiso(db, usuario, CONFIG), cust_id=cust_id)
    return [AccesoOut.model_validate(asdict(a)) for a in items]


@router.post("/accesos", response_model=AccesoOut, status_code=201)
def otorgar_acceso(
    datos: AccesoIn,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> AccesoOut:
    """Let a user read one customer's chats on one seller line, read-only (owner L-owner-0312-2). Only the line's
    owner or `whatsapp.config`; audited."""
    es_config = verificar_permiso(db, usuario, CONFIG)
    try:
        acceso = accesos.otorgar(db, usuario, es_config=es_config, **datos.model_dump())
    except ContactoError as error:
        raise _rechazo(error) from error
    (creado,) = accesos.listar(db, usuario, es_config=True, acceso_id=acceso.id)
    return AccesoOut.model_validate(asdict(creado))


@router.delete("/accesos/{acceso_id}", status_code=204)
def quitar_acceso(
    acceso_id: int = Path(..., ge=1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> Response:
    """End a read-only grant now. Only the line's owner or `whatsapp.config`; audited."""
    try:
        accesos.revocar(db, usuario, acceso_id, es_config=verificar_permiso(db, usuario, CONFIG))
    except ContactoError as error:
        raise _rechazo(error) from error
    return Response(status_code=204)
