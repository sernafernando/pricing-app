"""«Canceladas en viaje» (`services/cancelled_in_transit`)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints

View = Literal["waiting", "back", "lost", "old", "loose", "open"]
Method = Literal["label", "typed", "serial", "ean", "by_hand", "shipments"]
Condition = Literal["empty", "broken", "incomplete", "wrong_product", "other_serial"]
# Postgres does not store it.
NO_NUL = r"^[^\x00]*$"
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=NO_NUL)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=NO_NUL)]
ShippingId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=NO_NUL)]


class CarrierOut(BaseModel):
    id: int
    name: str
    color: Optional[str] = None


class ProductOut(BaseModel):
    name: str
    ean: str
    quantity: int
    needs_serial: bool
    serials: list[str] = []


class MarkOut(BaseModel):
    at: datetime
    by: str = Field(description="«Odoo» when Odoo did it")
    note: Optional[str] = None


class BackOut(MarkOut):
    method: Optional[Method] = Field(description="None: marked before this screen existed")
    condition: Optional[Condition] = None
    serial_read: bool = False
    other_serial: Optional[str] = None
    chosen_among: Optional[int] = None
    was_lost: Optional[MarkOut] = None


class ParcelOut(BaseModel):
    shipping_id: str
    sale: str
    products: list[ProductOut]
    units_read: int = 0
    units: int = 1
    carrier: Optional[CarrierOut] = None
    now_with: Optional[CarrierOut] = Field(None, description="Another one it was assigned to after it left")
    left_at: Optional[datetime] = None
    scanned_by: Optional[str] = None
    cancelled_at: Optional[datetime] = None
    days: int
    exit: Literal["visited", "shipped", "sent", "scan"] = Field(description="scan: only our scan says it left")
    delivered: Optional[Literal["ml", "shipments"]] = Field(
        None, description="Delivered in the end, by ML or by Envíos, after the messenger was charged: to be settled"
    )
    old: bool
    suggest_lost: bool
    back: Optional[BackOut] = None
    lost: Optional[MarkOut] = None
    invoiced: Optional[MarkOut] = None
    covered: Optional[MarkOut] = None


class LooseOut(MarkOut):
    id: int
    code_read: Optional[str] = None
    product: Optional[str] = None


class CountsOut(BaseModel):
    waiting: int
    late: int = Field(description="Of the waiting ones, a week or more")
    suggest_lost: int
    back_today: int
    back: int
    to_settle: int = Field(description="Came back after the messenger was invoiced or paid")
    lost: int
    loose: int


class ClaimOut(BaseModel):
    """What is lost of one messenger."""

    carrier: Optional[CarrierOut] = None
    parcels: int
    units: int


class BoardOut(BaseModel):
    start: datetime
    counts: CountsOut
    carriers: list[CarrierOut] = Field(description="Those of the parcels of every list, for the filter")
    parcels: list[ParcelOut] = []
    total: int = Field(0, description="Of the filtered list; `parcels` may be fewer")
    loose: list[LooseOut] = []
    to_invoice: list[ClaimOut] = []
    to_cover: list[ClaimOut] = []


class ScanIn(BaseModel):
    code: Code
    current: Optional[ShippingId] = Field(None, description="The parcel just read: a serial now is one of its units")
    of_another_box: Optional[int] = Field(
        None, description="`unit_id` of the same reading, written on the wrong parcel"
    )


class ReturnIn(BaseModel):
    method: Method = "by_hand"
    code_read: Optional[Code] = None
    serial: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100, pattern=NO_NUL)]] = None
    chosen_among: Optional[int] = Field(None, ge=1)
    condition: Optional[Condition] = None
    note: Optional[Note] = None


class AnswerOut(BaseModel):
    """What the depot reads after each scan."""

    kind: Literal["back", "progress", "choose", "other_serial", "already", "not_cancelled", "unknown"]
    tone: Literal["success", "warning", "error"]
    title: str
    text: str
    settle: Optional[str] = Field(None, description="The messenger had been invoiced for it, or had paid it")
    parcel: Optional[ParcelOut] = None
    choices: list[ParcelOut] = []
    method: Optional[Method] = Field(None, description="To send back with the choice")
    maybe_another_box: bool = Field(False, description="An EAN taken for the parcel just read; alone, it asks which")
    unit_id: Optional[int] = Field(None, description="maybe_another_box: the unit it wrote, if it wrote one")
    can_mark: bool = Field(False, description="not_cancelled: it has a label to mark as Retornado")
    shipping_id: Optional[str] = Field(None, description="not_cancelled: which one")


class ManyIn(BaseModel):
    shipping_ids: list[ShippingId] = Field(min_length=1, max_length=500)


class LostIn(ManyIn):
    note: Optional[Note] = None


class ChargeIn(ManyIn):
    kind: Literal["invoiced", "covered"]
    on: bool = True


class UndoIn(BaseModel):
    kind: Literal["returned", "lost"]


class LooseIn(BaseModel):
    code: Optional[Code] = None
    note: Optional[Note] = None


class AssignIn(BaseModel):
    shipping_id: ShippingId


class DoneOut(BaseModel):
    changed: int
