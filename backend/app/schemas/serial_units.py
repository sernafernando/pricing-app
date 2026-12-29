"""What "Seriar productos" sends and receives (`routers/serial_units`)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator


# Today's purchases go by their number; the orders made in Pricing, as "N12".
PurchaseId = Union[int, Annotated[str, Field(pattern=r"^N[1-9][0-9]{0,17}$")]]


class PurchaseSummary(BaseModel):
    id: PurchaseId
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
    pod_id: Optional[int] = None
    supplier_order_line_id: Optional[int] = Field(
        None, description="In an order made in Pricing, instead of the others"
    )
    item_id: int

    @model_validator(mode="after")
    def _of_one_purchase(self) -> LineIn:
        if (self.pod_id is None) == (self.supplier_order_line_id is None):
            raise ValueError("Falta el renglón de la compra")
        return self


class UnitOut(BaseModel):
    id: int
    serial: str


class SerialLineOut(LineIn):
    pedido_id: Optional[int] = None
    supplier_order_id: Optional[int] = None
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


class WaitingProduct(BaseModel):
    item_id: int
    code: str
    name: str
    missing: int = Field(description="Units that arrived and have no serial yet, in all the purchases")


class Choice(BaseModel):
    """What the person answered for one column."""

    item_id: Optional[int] = None
    pedido_id: Optional[PurchaseId] = None


class ProductOption(BaseModel):
    item_id: int
    name: str


class PurchaseOption(BaseModel):
    pedido_id: PurchaseId
    number: str
    supplier: str
    missing: int


class LeftOut(BaseModel):
    serial: str
    code: Literal["long", "invisible", "repeated", "ean", "taken", "title", "digits", "cell", "column"]
    reason: str
    other_product: Optional[str] = None


class FileColumn(BaseModel):
    """One product of the file. With `blocked` or a question (`products`, `purchases`) none of its serials go in."""

    column: Optional[str] = Field(None, description="Its letter in the Excel, with one product per column")
    code: str = Field(description="The EAN")
    name: Optional[str] = Field(None, description="Empty when the EAN is of no product, or of two")
    purchase: Optional[str] = Field(None, description="Number of the purchase the units came in")
    found: int = Field(description="Cells with something, without the EAN")
    enters: int = 0
    waiting: int = Field(0, description="Units without serial before this file")
    numbers: int = Field(0, description="How many of the ones that go in were numbers in the Excel")
    in_gbp: int = Field(0, description="How many of the ones that go in GBP has in another product or as sold")
    left_out: list[LeftOut] = []
    blocked: Optional[str] = None
    products: list[ProductOption] = []
    purchases: list[PurchaseOption] = []


class FileOut(BaseModel):
    saved: bool
    columns: list[FileColumn]
