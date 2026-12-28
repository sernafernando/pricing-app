"""What "Seriar productos" sends and receives (`routers/serial_units`)."""

from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field


class PurchaseSummary(BaseModel):
    id: int
    number: str
    supplier: str
    arrived_on: date
    state: str
    products: int = Field(description="Lines whose product needs a serial")
    missing: int = Field(description="Units that arrived and have no serial yet")


class PurchasesOut(BaseModel):
    enabled: bool
    purchases: list[PurchaseSummary]
    more: bool = Field(False, description="There are older ones: only the last to arrive are listed")


class LineIn(BaseModel):
    """Which line of the purchase, as the detail gave it."""

    oc_comp_id: Optional[int] = None
    oc_bra_id: Optional[int] = None
    oc_poh_id: Optional[int] = None
    pod_id: int
    item_id: int


class UnitOut(BaseModel):
    id: int
    serial: str


class SerialLineOut(LineIn):
    pedido_id: int
    code: str = Field(description="GBP's code of the product: its EAN")
    name: str
    arrived: int
    pending: int
    units: list[UnitOut] = Field(description="The units in stock, one per serial")


class PurchaseOut(PurchaseSummary):
    lines: list[SerialLineOut]


class ScanIn(BaseModel):
    line: LineIn
    serial: str = Field(min_length=1, max_length=200)
    operador_id: Optional[int] = None


class RejectedOut(BaseModel):
    serial: str
    code: Literal["empty", "long", "invisible", "repeated", "ean", "taken"]
    reason: str


class ScanOut(BaseModel):
    """The purchase as it is after the scan; `rejected` when the serial did not go in."""

    purchase: PurchaseOut
    rejected: Optional[RejectedOut] = None
    notice: Optional[str] = Field(None, description="It went in, but there is something to look at")
