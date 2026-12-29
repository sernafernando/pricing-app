"""The invoice and the payments of a purchase made in Pricing, as Odoo has them (`services/supplier_order_odoo`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.supplier_order import Id, Reason

Day = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2999, 12, 31))]


def _padded(number: str) -> str:
    shop, own = number.split("-")
    return f"{shop:0>5}-{own:0>8}"


# As Odoo keeps it, so the one that is undone is the one that was entered.
InvoiceNumber = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{1,5}-[0-9]{1,8}$"), AfterValidator(_padded)
]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BillIn(_In):
    number: InvoiceNumber
    date: Day


class BillUndo(_In):
    number: InvoiceNumber
    reason: Reason


class PaymentIn(_In):
    # Which one of its order it is, as the person sees them: the same one sent twice is made once.
    position: int = Field(ge=1, le=1000)
    source_id: Id
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    date: Day


class PaymentUndo(_In):
    reason: Reason


class BillOut(BaseModel):
    number: str
    date: date
    total: Decimal
    owed: Decimal


class PaymentOut(BaseModel):
    position: int
    source: str
    amount: Decimal
    date: date
    undone: bool


class OrderMoney(BaseModel):
    """`off`: Pricing is not connected. `absent`: approved, and not in Odoo yet. The amounts are only of those there."""

    status: Literal["off", "dollars", "absent", "present", "cancelled"]
    name: str | None = None
    total: Decimal | None = None
    owed: Decimal | None = None
    paid: bool = False
    bills: list[BillOut] = []
    payments: list[PaymentOut] = []


class Source(BaseModel):
    """`ready` is false when Odoo is missing its account: it can't be paid from it."""

    id: int
    name: str
    type: Literal["cash", "bank"]
    currency: str
    balance: Decimal
    ready: bool
