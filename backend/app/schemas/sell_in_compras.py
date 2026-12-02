"""Schemas of `GET /sell-in/compras/operaciones/{id}/facturado` (sell in factura items, design §3 UI flow step 2)."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel

Moneda = Literal["ARS", "USD"]


class SellInFacturadoItemOut(BaseModel):
    """One row of an invoice line's items grid: an invoiced line (units, unit price and net without IVA, in the invoice
    currency) or, while nothing is invoiced, an OC line (ordered units, no price)."""

    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    categoria: Optional[str]
    cantidad: int
    precio_unit: Optional[Decimal]  # net / units; None on an OC line or a net that mixes currencies
    neto: Optional[Decimal]
    moneda: Optional[Moneda]
    # The product's cost, for the "Proporcional al costo" preview of a group's total (`sell_out.criterio`).
    costo: Optional[Decimal]
    moneda_costo: Optional[Moneda]
    # Q4 (owner L3 "opción 2"): an invoiced item missing from the asked bonus's item list ("Ítem nuevo sin cargar").
    sin_cargar: bool = False
    # That bonus's % purchase kept the item's amount but got no % for costo SI (no cost, or 1000 % or more): to review.
    sin_porcentaje: bool = False


class SellInFacturadoOut(BaseModel):
    pedido_id: int
    facturado: bool  # False: nothing invoiced yet, `items` are the OC lines
    moneda: Optional[Moneda]  # the invoice currency when every line shares one
    # ARS per USD the engine converts at: the operation's own rate, else the BNA rate of its invoice date.
    tipo_cambio: Optional[Decimal]
    tasa_bna: Optional[Decimal]  # the latest BNA rate: the costs of a "costo" split convert at it
    items: list[SellInFacturadoItemOut]
