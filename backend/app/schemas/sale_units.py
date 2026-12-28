"""What the scanning of a sale sends and receives (`routers/sale_units`)."""

from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field


class TickOut(BaseModel):
    id: int
    serial: str
    returned: bool = Field(False, description="The customer gave it back after the invoice")


class PartOut(BaseModel):
    """A product to scan: the one of the line, or a part of its PC or combo."""

    item_id: int
    code: str
    name: str
    needs_serial: bool
    needed: int
    serials: list[TickOut] = []
    counted: int = Field(0, description="Without serial: how many were ticked")

    @property
    def done(self) -> int:
        return len(self.serials) + self.counted


class SaleLineOut(BaseModel):
    item_id: int
    code: str
    name: str
    quantity: int
    kind: Literal["serial", "ean", "parts", "none"] = Field(description="none: it is not goods")
    parts: list[PartOut] = Field(description="What is scanned for it; itself, unless it is made of parts")


class LeftOverOut(BaseModel):
    """Ticked, and the sale does not have it any more."""

    item_id: int
    name: str
    serials: list[TickOut] = []
    counted: int = 0


class ShipmentOut(BaseModel):
    day: date
    carrier: Optional[str] = None


class SaleUnitsOut(BaseModel):
    id: int
    enabled: bool = Field(description="Off, the sale is invoiced as always and nothing is scanned")
    can_change: bool = Field(False, description="Neither annulled nor invoiced")
    customer: str = ""
    shipment: Optional[ShipmentOut] = None
    needed: int = 0
    done: int = 0
    missing: str = Field("", description="In words: 1 monitor, 7 mouse y 1 disco")
    lines: list[SaleLineOut] = []
    left_over: list[LeftOverOut] = []
    problem: Optional[str] = Field(None, description="Why it is not known yet what has to be scanned")


class WaitingSale(BaseModel):
    id: int
    customer: str
    needed: int
    done: int
    missing: str


class WaitingSalesOut(BaseModel):
    enabled: bool
    sales: list[WaitingSale]


class ScanIn(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    item_id: Optional[int] = Field(None, description="Which one it is, when two products of the sale share the EAN")


class CountIn(BaseModel):
    item_id: int
    quantity: int = Field(ge=1, le=99_999)
    by_hand: bool = Field(False, description="The box has no EAN: nobody scanned any")


class Choice(BaseModel):
    item_id: int
    name: str


class AnswerOut(BaseModel):
    """What to tell whoever scanned."""

    tone: Literal["success", "warning", "error"]
    title: str
    text: str
    item_id: Optional[int] = Field(None, description="The product it was counted for, with `left` more to count")
    left: int = 0
    choices: list[Choice] = []


class TickedOut(BaseModel):
    sale: SaleUnitsOut
    answer: Optional[AnswerOut] = None
