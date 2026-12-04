"""Shapes of the WhatsApp inbox (WAHA bandeja B1): one chat of the list, the list with its filter counts and lines."""

from dataclasses import asdict
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel

from app.services.whatsapp_bandeja import ChatBandeja


class UltimoOut(BaseModel):
    """The chat's last message: `texto` is cut for the list and None for media without caption or a deleted one."""

    de_mi: bool
    tipo: Optional[str] = None
    texto: Optional[str] = None
    tiene_media: bool
    eliminado: bool


class VendedorOut(BaseModel):
    """The chat's effective vendedor (owner L9). `fuente`: gbp / pricing (the linked customer's), telefono (the
    phone's owner) or None with no vendedor ("Sin asignar")."""

    sm_id: Optional[int] = None
    nombre: Optional[str] = None
    fuente: Optional[str] = None


class ChatOut(BaseModel):
    """A 1:1 chat of the inbox. `estado`: pendiente, vinculado, prospecto, no_cliente or interno;
    `sin_responder_desde`: the customer's last message when it waits an answer for more than an hour."""

    chat_id: int
    telefono: str
    nombre: Optional[str] = None
    phone_id: int
    linea: str
    estado: str
    volvio_a_escribir: bool
    ultimo_mensaje: Optional[datetime] = None
    sin_responder_desde: Optional[datetime] = None
    ultimo: Optional[UltimoOut] = None
    cust_id: Optional[int] = None
    cliente: Optional[str] = None
    vendedor: VendedorOut


class ConteosOut(BaseModel):
    """Chats per filter on the chosen line. `mios` is None when the user is no GBP vendedor."""

    todos: int
    mios: Optional[int] = None
    sin_responder: int
    por_vincular: int
    internos: int


class LineaOut(BaseModel):
    phone_id: int
    linea: str


class ChatsListaOut(BaseModel):
    items: List[ChatOut]
    total: int
    conteos: ConteosOut
    lineas: List[LineaOut]


def chat_out(chat: ChatBandeja) -> ChatOut:
    return ChatOut.model_validate(asdict(chat))
