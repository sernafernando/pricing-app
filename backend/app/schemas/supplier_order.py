"""What the screens of the new purchases send and receive (`services/supplier_orders`)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self

from fastapi import Path
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Currency = Literal["ARS", "USD"]
Status = Literal["borrador", "pendiente_aprobacion", "aprobado", "rechazado", "cancelado", "en_cuenta_corriente"]
Reception = Literal["recibido", "con_faltantes", "controlado"]
Process = Literal["por_recibir", "recibido", "faltantes_sin_res", "faltantes_con_res", "controlado"]
AttachmentKind = Literal["factura", "presupuesto", "comprobante", "otro"]
Id = Annotated[int, Field(gt=0, le=2_147_483_647)]
# In the address: a number the column can't hold is a 422.
OrderId = Annotated[int, Path(gt=0, le=9_223_372_036_854_775_807)]
Rate = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]


def _storable(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Tiene un carácter que no se puede guardar")
    return value


Text = Annotated[str, AfterValidator(_storable)]
# The constraints go before the check: after it, pydantic does not strip.
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000), AfterValidator(_storable)
]
# Bounds that keep the biggest order inside its columns.
Lines = Annotated[list["LineIn"], Field(min_length=1, max_length=200)]


class _In(BaseModel):
    # A total, a status or a paid amount sent by hand is refused, not ignored.
    model_config = ConfigDict(extra="forbid")


class LineIn(_In):
    item_id: Id
    warehouse_id: Id
    quantity: int = Field(gt=0, le=100_000)
    unit_cost: Decimal = Field(ge=0, le=100_000_000, decimal_places=4)
    discount: Decimal = Field(Decimal(0), ge=0, le=100, decimal_places=2)


class _Papers(_In):
    payment_terms: Text | None = Field(None, max_length=200)
    payment_date: date | None = None
    needs_pickup: bool = False
    invoice_number: Text | None = Field(None, max_length=50)
    invoice_documents: Text | None = Field(None, max_length=500)
    order_documents: Text | None = Field(None, max_length=500)
    notes: Text | None = Field(None, max_length=5000)


class OrderCreate(_Papers):
    company_id: Id
    supplier_id: Id
    currency: Currency
    exchange_rate: Rate | None = None
    lines: Lines


class _Changes(_Papers):
    """Only what is sent changes; an optional one sent empty is cleared."""

    company_id: Id | None = None
    supplier_id: Id | None = None
    currency: Currency | None = None
    needs_pickup: bool | None = None
    lines: Lines | None = None

    @model_validator(mode="after")
    def _never_empty(self) -> Self:
        for field in ("company_id", "supplier_id", "currency", "needs_pickup", "lines"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} no puede quedar vacío")
        return self


class OrderUpdate(_Changes):
    exchange_rate: Rate | None = None


class OrderCorrect(_Changes):
    reason: Annotated[Reason, Field(min_length=5)]


class RateChange(_In):
    exchange_rate: Rate
    reason: Reason


class OrderApprove(_In):
    payment_date: date | None = None


class OrderReject(_In):
    action: Literal["devolver_a_borrador", "cancelar_definitivo"]
    reason: Reason


class OrderCancel(_In):
    reason: Reason | None = None


class WithReason(_In):
    reason: Reason


class UnitsIn(_In):
    line_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    quantity: int = Field(gt=0, le=100_000)
    already: int | None = Field(
        None, ge=0, le=100_000, description="The units saved before, as the screen shows them. If they changed: 409"
    )


def _each_line_once(lines: list[UnitsIn]) -> list[UnitsIn]:
    if len({one.line_id for one in lines}) != len(lines):
        raise ValueError("Hay un producto repetido")
    return lines


Units = Annotated[list[UnitsIn], Field(max_length=200), AfterValidator(_each_line_once)]


class ArrivalIn(_In):
    lines: Annotated[Units, Field(min_length=1)]


class CountIn(_In):
    lines: Units
    missing_text: Reason | None = None
    responsible_id: Id | None = None
    notes: Reason | None = None
    keep_open: bool = Field(False, description="Guardar y seguir después")

    @model_validator(mode="after")
    def _one_or_the_other(self) -> CountIn:
        if self.keep_open and (self.missing_text or self.responsible_id):
            raise ValueError("Para marcar faltantes el conteo no puede quedar abierto")
        return self


class ResolveIn(_In):
    text: Reason


class Named(BaseModel):
    id: int
    name: str


class Options(BaseModel):
    """What the form and the filters let choose."""

    companies: list[Named]
    suppliers: list[Named]
    warehouses: list[Named]
    creators: list[Named]


class ProductOut(BaseModel):
    item_id: int
    code: str
    name: str
    vat_rate: Decimal


class LineOut(BaseModel):
    id: int
    item_id: int
    code: str
    name: str
    warehouse_id: int
    warehouse_name: str | None
    quantity: int
    unit_cost: Decimal
    discount: Decimal
    vat_rate: Decimal
    net: Decimal


class VatOut(BaseModel):
    rate: Decimal
    amount: Decimal


class EventOut(BaseModel):
    id: int
    kind: str
    user_name: str
    data: dict[str, Any]
    created_at: datetime


class OrderSummary(BaseModel):
    id: int
    number: str
    status: Status
    company_id: int
    company_name: str
    supplier_id: int
    supplier_name: str
    currency: Currency
    exchange_rate: Decimal | None
    total: Decimal
    payment_terms: str | None
    payment_date: date | None
    created_by_name: str
    created_at: datetime
    reception: Reception | None
    process: Process | None
    payment_unknown: str | None = Field(
        description="Why it is not known if it is paid, nor its process, for the person"
    )
    receiving: bool
    arrival_stopped: str | None = Field(description="Why the rest of one that arrived in part can't be received now")
    line_count: int
    units: int
    can_delete: bool
    needs_pickup: bool


class OrderPage(BaseModel):
    items: list[OrderSummary]
    total: int
    notice: str | None = Field(description="Why the paid ones that wait to arrive are not in the list, if so")


class OrderDetail(OrderSummary):
    company_legal_name: str | None
    company_tax_id: str | None
    company_address: str | None
    net: Decimal
    vat: Decimal
    vat_by_rate: list[VatOut]
    invoice_number: str | None
    invoice_documents: str | None
    order_documents: str | None
    notes: str | None
    approved_by_name: str | None
    corrects_id: int | None
    corrects_number: str | None
    corrected_by_id: int | None
    corrected_by_number: str | None
    lines: list[LineOut]
    events: list[EventOut]


class AttachmentOut(BaseModel):
    """With today's names: the screen that shows it is the same (`AdjuntosPanel`)."""

    id: int
    nombre_archivo: str
    mime_type: str
    tamano_bytes: int
    tipo: AttachmentKind | None
    subido_por_nombre: str | None
    created_at: datetime


class UndoWithSerials(_In):
    serials: int = Field(ge=0, le=1_000_000, description="How many the person was told that come out")


class SerialsOut(BaseModel):
    on: bool = Field(description="They are loaded in Seriar productos: the reception asks for them")
    loaded: int
    products: int


class ReceptionLine(BaseModel):
    line_id: int
    code: str
    name: str
    ean: str
    warehouse_name: str | None
    ordered: int
    arrived: int
    counted: int
    serials: int | None = Field(description="The ones it has; empty when it needs none, or they are not loaded here")


class ReceptionOut(BaseModel):
    order_id: int
    number: str
    status: Status
    reception: Reception | None
    process: Process | None
    arrival_stopped: str | None
    needs_pickup: bool
    responsible_id: int
    missing_text: str | None
    resolution: str | None
    serials: SerialsOut | None
    lines: list[ReceptionLine]


class TrashOut(BaseModel):
    id: int
    number: str
    status: Status
    reason: str
    supplier_name: str
    company_name: str
    currency: Currency
    total: Decimal
    deleted_by_name: str
    created_at: datetime


class TrashDetail(TrashOut):
    snapshot: dict[str, Any]


class TrashPage(BaseModel):
    items: list[TrashOut]
    total: int
