"""Schemas of linking a line's phone (`/api/whatsapp/vinculacion`, `/api/whatsapp/lineas/{id}/vinculacion`)."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class LineaVinculableOut(BaseModel):
    phone_id: int
    linea: str
    compartida: bool
    propia: bool
    aviso: bool
    ultimos4: Optional[str] = None
    estado: Literal["conectada", "iniciando", "desvinculada", "otro_numero", "falta_numero", "passkey", "sin_dato"]
    puede: bool


class VincularIn(BaseModel):
    numero: Optional[str] = Field(None, max_length=40, description="The line's number, only for a line without it")


class PasoOut(BaseModel):
    paso: Literal["iniciando", "qr", "vinculada", "otro_numero", "passkey", "vencido"]
    linea: str
    ultimos4: Optional[str] = None
    escaneado4: Optional[str] = None
    qr: Optional[str] = Field(None, repr=False, description="Base64 PNG, only for who asked; never stored nor logged")
