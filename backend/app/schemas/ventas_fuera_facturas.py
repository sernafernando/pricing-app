"""Schemas of invoicing a venta por fuera (`/api/ventas-fuera-pedidos/{id}/documentos`). Money goes as text."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, StringConstraints


class FacturarIn(BaseModel):
    """What the operator saw: with another version or total, nothing is sent."""

    model_config = ConfigDict(extra="forbid")

    actualizado_el: datetime
    total: Decimal


class AcreditarIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    motivo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]


class AnularIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    motivo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]


class CerrarIn(BaseModel):
    """What was found out of a document whose answer never came."""

    model_config = ConfigDict(extra="forbid")

    nota: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=400)]


class MotivoOut(BaseModel):
    """Why it cannot be invoiced, and which customer or product has to be corrected."""

    texto: str
    cust_id: Optional[int] = None
    item_id: Optional[int] = None


class ReceptorOut(BaseModel):
    nombre: Optional[str] = None
    documento_tipo: Optional[str] = None
    documento: Optional[str] = None
    condicion_iva: Optional[str] = None


class DocumentoOut(BaseModel):
    id: int
    clase: str
    origen_id: Optional[int] = None
    estado: str
    # Sent, and nobody knows yet whether it was issued.
    sin_respuesta: bool = False
    # The administrators were told.
    necesita_persona: bool = False
    # Whether this user may ask for it again or close it.
    puede_resolver: bool = False
    # Whether this user may ask for it again. With each one's own Odoo key, also who invoices: it goes on in their name.
    can_ask_again: bool = False
    # What a person found when closing it, and who.
    nota: Optional[str] = None
    resuelto_por: Optional[str] = None
    # Which ARCA issued it: anything but `production` is a test. None until it is issued.
    ambiente: Optional[str] = None
    # Why it was refused, or why there is no answer.
    error: Optional[str] = None
    letra: Optional[str] = None
    numero: Optional[str] = None
    fecha: Optional[date] = None
    cae: Optional[str] = None
    cae_vence: Optional[date] = None
    # ARCA's once it is issued; before that, those of its lines.
    neto: Decimal
    importe_iva: Decimal
    total: Decimal
    # Of a credit note.
    motivo: Optional[str] = None
    tiene_pdf: bool = False
    puede_acreditar: bool = False
    creado_por: Optional[str] = None
    creado_el: datetime


class DocumentosOut(BaseModel):
    ambiente: str
    # The version of the sale these are of: `facturar` asks for it.
    actualizado_el: datetime
    puede_facturar: bool
    # `borrador`, `confirmado` or `anulado`.
    sale_state: str
    # Its invoice was credited: the sale is corrected and invoiced again, or annulled.
    needs_decision: bool
    can_cancel: bool
    motivos: list[MotivoOut]
    receptor: ReceptorOut
    total: Decimal
    documentos: list[DocumentoOut]
