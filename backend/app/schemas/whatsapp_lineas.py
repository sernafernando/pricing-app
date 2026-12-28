"""WhatsApp lines and familiar numbers (whatsapp-familiar-plan F3): the API contract agreed with the screen."""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from app.services.whatsapp_lineas import MAX_NUMEROS


class DuenoOut(BaseModel):
    usuario_id: int
    nombre: str


class LineaOut(BaseModel):
    phone_id: int
    session: str
    label: str
    activa: bool
    owner: Optional[DuenoOut] = None
    familiares: int
    numero: Optional[str] = None


class LineaIn(BaseModel):
    session: str = Field(..., min_length=1, max_length=100)
    label: str = Field(..., min_length=1, max_length=100)
    owner_usuario_id: Optional[int] = Field(None, ge=1)
    numero: Optional[str] = Field(None, max_length=40)


class LineaCambios(BaseModel):
    """Only the fields sent change; `owner_usuario_id: null` removes the owner."""

    label: Optional[str] = Field(None, min_length=1, max_length=100)
    owner_usuario_id: Optional[int] = Field(None, ge=1)
    activa: Optional[bool] = None
    numero: Optional[str] = Field(None, max_length=40)
    confirmar_sin_familiares: bool = False


class NumerosIn(BaseModel):
    numeros: List[str] = Field(..., max_length=MAX_NUMEROS)


class RechazoOut(BaseModel):
    """One number a pre-load did not store, by its last 4 digits, and why."""

    ultimos4: str
    motivo: Literal["invalido", "interno", "vinculado"]


class PrecargaOut(BaseModel):
    agregados: int
    ya_estaban: int
    invalidos: int  # not a phone
    internos: int  # one of our staff's numbers (the internos list): never a familiar
    vinculados: int  # numbers whose chat on the line is linked to a customer: not loaded
    rechazados: List[RechazoOut]  # every number not loaded (the invalid ones first)


class CargadoPorOut(BaseModel):
    nombre: str


class FamiliarOut(BaseModel):
    id: int
    numero: Optional[str] = None  # whole only for the line's owner
    ultimos4: str
    cargado_por: Optional[CargadoPorOut] = None
    creado_en: datetime
    heredado: bool  # not bound to the line's current owner: its chat is hidden from everyone


class FamiliaresOut(BaseModel):
    total: int
    items: List[FamiliarOut]


class MarcaOut(BaseModel):
    familiar: bool
