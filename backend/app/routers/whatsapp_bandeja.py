"""The WhatsApp inbox (WAHA bandeja B1; owner L7 Q3 "por ahora ponelo con un permiso", L9, L20-L21): the chats the
reconcile stored, for users with `whatsapp.ver`. Read-only: nothing here calls WAHA or sends a message (L2; replying
from Pricing is a later stage, L21)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.whatsapp_bandeja import ChatsListaOut, ConteosOut, LineaOut, chat_out
from app.services import whatsapp_bandeja as servicio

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
