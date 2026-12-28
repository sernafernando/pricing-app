"""Schemas of what we charge for a shipment (`/api/config-operaciones/precios-envio`). Money goes as text."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Zone = Literal["CABA", "Cordón 1", "Cordón 2", "Cordón 3"]
Size = Literal["chico", "mediano", "grande"]
# In pesos, with VAT.
Price = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]


class PriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone: Zone
    size: Size
    price: Price
    valid_from: date


class PricesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prices: list[PriceIn] = Field(min_length=1, max_length=100)


class PriceOut(BaseModel):
    # In force today. None: the only one there is starts another day.
    price: Optional[Decimal] = None
    valid_from: Optional[date] = None
    # The first one that takes its place.
    next_price: Optional[Decimal] = None
    next_from: Optional[date] = None


class ZoneOut(BaseModel):
    zone: Zone
    prices: dict[Size, Optional[PriceOut]]
    # What the carriers charge us today, without VAT: from the cheapest to the dearest.
    cost_min: Optional[Decimal] = None
    cost_max: Optional[Decimal] = None


class PricesOut(BaseModel):
    zones: list[ZoneOut]
