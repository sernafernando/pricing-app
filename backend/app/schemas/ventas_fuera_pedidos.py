"""Schemas of the entry of ventas por fuera (`/api/ventas-fuera-pedidos`). Money goes as text, never as a float."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.clientes_alta import VendedorOut

Id = Annotated[int, Field(gt=0, lt=2**31)]


class OpcionesOut(BaseModel):
    vendedores: list[VendedorOut]
    vendedor: Optional[VendedorOut] = None
    vendedor_editable: bool


class ClienteOut(BaseModel):
    cust_id: int
    nombre: Optional[str] = None
    documento_tipo: Optional[str] = None
    documento: Optional[str] = None
    condicion_iva: Optional[str] = None
    localidad: Optional[str] = None
    # Why it cannot be chosen: inactive, or without Pricing's own record (`odoo_clientes`), the one that goes to Odoo.
    motivo: Optional[str] = None


class ProductoOut(BaseModel):
    item_id: int
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None
    iva: Optional[Decimal] = None
    # Per unit, without IVA, in pesos: what Tienda shows today. None: it has no such price.
    precio_gremio: Optional[Decimal] = None
    precio_sugerido: Optional[Decimal] = None
    # Why it cannot be sold here; None when it can.
    motivo: Optional[str] = None


class LineaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: Id
    cantidad: int = Field(ge=1, le=99_999)
    precio_neto: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


class PedidoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pricing_cust_id: Id
    sm_id: Optional[Id] = None
    lineas: list[LineaIn] = Field(min_length=1, max_length=200)


class PedidoCambioIn(PedidoIn):
    # What the screen had read: with another one, somebody else saved it meanwhile.
    actualizado_el: datetime


class LineaOut(BaseModel):
    item_id: int
    codigo: Optional[str] = None
    descripcion: str
    cantidad: int
    precio_neto: Decimal
    iva: Decimal
    subtotal: Decimal


class IvaOut(BaseModel):
    tasa: Decimal
    importe: Decimal


class PedidoOut(BaseModel):
    id: int
    estado: str
    editable: bool
    cliente: ClienteOut
    vendedor: Optional[VendedorOut] = None
    lineas: list[LineaOut]
    neto: Decimal
    iva: list[IvaOut]
    total: Decimal
    creado_por: Optional[str] = None
    creado_el: datetime
    actualizado_el: datetime


class PedidosOut(BaseModel):
    total: int
    pedidos: list[PedidoOut]
