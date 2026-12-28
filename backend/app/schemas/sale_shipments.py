"""Schemas of the shipments of a venta por fuera (`/api/ventas-fuera-pedidos/{id}/envios`). The fields of the window are
those of `etiquetas_shared.CrearDesdePedidoRequest`: it is the same window."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


def _text(maximum: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=maximum)]


def _optional(maximum: int):
    return Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=maximum)]]


class ShipmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fecha_envio: date
    receiver_name: _text(500)
    street_name: _text(500)
    street_number: _text(50) = "S/N"
    zip_code: _text(50)
    city_name: _text(500)
    phone: _optional(100) = None
    comment: _optional(1000) = None
    deposito_mensaje: _optional(1000) = None
    logistica_id: Optional[int] = None
    transporte_id: Optional[int] = None
    # The carrier does not do that zone, and the person said to assign it all the same.
    asignar_igual: bool = False

    @field_validator("phone", "comment", "deposito_mensaje")
    @classmethod
    def _empty_is_none(cls, value: Optional[str]) -> Optional[str]:
        return value or None


class NewShipmentIn(ShipmentIn):
    # How many in force the person was seeing: with more there, somebody loaded one meanwhile, or this one was sent twice.
    seen: int = Field(default=0, ge=0)


class CarrierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str


class TransportOut(CarrierOut):
    direccion: Optional[str] = None
    telefono: Optional[str] = None
    horario: Optional[str] = None


class PrefillOut(BaseModel):
    """What the window starts with: the customer's card."""

    receiver_name: str = ""
    phone: str = ""
    street_name: str = ""
    street_number: str = ""
    zip_code: str = ""
    city_name: str = ""


class ShipmentOut(PrefillOut):
    shipping_id: str
    fecha_envio: date
    logistica_id: Optional[int] = None
    logistica: Optional[str] = None
    transporte_id: Optional[int] = None
    transporte: Optional[str] = None
    comment: str = ""
    deposito_mensaje: str = ""
    # ready_to_ship, shipped or delivered.
    status: str
    # Why it does not count any more: envio_cancelado, duplicado, mal_pasado or otro.
    flag: Optional[str] = None
    flag_reason: Optional[str] = None
    scanned_at: Optional[datetime] = None
    can_correct: bool
    # Who the sale was for when it was loaded, if that changed since.
    previous_customer: Optional[str] = None
    # Only for who sees costs in Envíos. With a source and no cost: nobody knows it yet.
    cost: Optional[Decimal] = None
    # As in ventas por fuera (`ventas_fuera_pdf/envios.fuentes`).
    cost_source: Optional[str] = None


class ShipmentsOut(BaseModel):
    # Off: nothing is loaded from here.
    enabled: bool
    can_load: bool
    shipments: list[ShipmentOut]
    # What the window needs; only for who may load.
    prefill: Optional[PrefillOut] = None
    logisticas: list[CarrierOut] = []
    transportes: list[TransportOut] = []
    # Of the whole sale with its shipments, for who sees both the cost and the markup. None: a cost is not known.
    markup: Optional[Decimal] = None
