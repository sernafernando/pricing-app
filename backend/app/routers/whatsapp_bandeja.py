"""The WhatsApp inbox (WAHA bandeja B1; owner L7 Q3 "por ahora ponelo con un permiso", L9, L20-L21): the chats the
reconcile stored, for users with `whatsapp.ver`. Read-only: nothing here calls WAHA or sends a message (L2; replying
from Pricing is a later stage, L21)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.cliente_contacto import datos_out
from app.schemas.whatsapp_bandeja import (
    ChatDetalleOut,
    ChatsListaOut,
    ConteosOut,
    LineaOut,
    MensajeOut,
    MensajesOut,
    chat_out,
)
from app.services import cliente_contacto
from app.services import whatsapp_bandeja as servicio
from app.services.cliente_contacto import ContactoError

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PERMISO = "whatsapp.ver"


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
    `mios`: chats whose effective vendedor (the linked customer's, else the phone's owner) is the user's GBP vendedor."""
    items, total, conteos, lineas = servicio.listar_chats(
        db,
        phone_id=phone_id,
        filtro=filtro,
        q=q,
        sm_usuario=usuario.sm_id,
        limit=limit,
        offset=offset,
    )
    return ChatsListaOut(
        items=[chat_out(c) for c in items],
        total=total,
        conteos=ConteosOut(**conteos),
        lineas=[LineaOut(phone_id=x.phone_id, linea=x.linea) for x in lineas],
    )


@router.get("/chats/{chat_id}", response_model=ChatDetalleOut)
def ver_chat(
    chat_id: int = Path(..., ge=1),
    _: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ChatDetalleOut:
    """One inbox chat with the linked customer's effective contacts and vendedor, and the customer's other chats."""
    try:
        actual, otros = servicio.chat(db, chat_id)
    except ContactoError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    datos = cliente_contacto.datos_clientes(db, [actual.cust_id]).get(actual.cust_id) if actual.cust_id else None
    return ChatDetalleOut(
        chat=chat_out(actual),
        cliente=datos_out(datos) if datos else None,
        otros_chats=[chat_out(c) for c in otros],
    )


@router.get("/chats/{chat_id}/mensajes", response_model=MensajesOut)
def ver_mensajes(
    chat_id: int = Path(..., ge=1),
    antes_de: Optional[int] = Query(None, ge=1, description="Id del mensaje: trae los anteriores a él"),
    limit: int = Query(50, ge=1, le=200),
    _: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> MensajesOut:
    """A page of the chat's stored messages, oldest first (the newest page without `antes_de`)."""
    try:
        items, hay_mas = servicio.mensajes(db, chat_id, antes_de=antes_de, limit=limit)
    except ContactoError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    return MensajesOut(items=[MensajeOut.model_validate(asdict(m)) for m in items], hay_mas=hay_mas)
