"""Schemas of the entry of ventas por fuera (`/api/ventas-fuera-pedidos`). Money goes as text, never as a float."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.clientes_alta import VendedorOut
from app.schemas.sale_shipments import ChargeOut
from app.schemas.shipping_prices import Price

Id = Annotated[int, Field(gt=0, lt=2**31)]
# What was typed: a unit price with or without IVA, a markup, or the line's whole amount left by the order's price.
Modo = Literal["con_iva", "sin_iva", "markup", "importe_con_iva", "importe_sin_iva"]
ModoPedido = Literal["con_iva", "sin_iva", "markup"]
Valor = Annotated[Decimal, Field(max_digits=18, decimal_places=6)]


# The state of a sale in the list: `services/sales_list`.
SaleState = Literal[
    "draft", "sending", "unanswered", "review", "refused", "closed", "invoiced", "credited", "cancelled"
]


class OpcionesOut(BaseModel):
    vendedores: list[VendedorOut]
    vendedor: Optional[VendedorOut] = None
    vendedor_editable: bool
    # Whether this user types and sees markups (`ventas_fuera.ver_markup`): a markup tells the cost.
    ver_markup: bool


class ClienteOut(BaseModel):
    cust_id: int
    nombre: Optional[str] = None
    documento_tipo: Optional[str] = None
    documento: Optional[str] = None
    condicion_iva: Optional[str] = None
    localidad: Optional[str] = None
    # Why it cannot be chosen: it is inactive, or our own company.
    motivo: Optional[str] = None


class ProductoOut(BaseModel):
    item_id: int
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None
    iva: Optional[Decimal] = None
    # Per unit, in pesos: what Tienda shows today, without IVA and with it. None: it has no such price.
    precio_gremio: Optional[Decimal] = None
    precio_sugerido: Optional[Decimal] = None
    precio_gremio_con_iva: Optional[Decimal] = None
    precio_sugerido_con_iva: Optional[Decimal] = None
    # Their markups, only for who may see them and with a known cost.
    markup_gremio: Optional[Decimal] = None
    markup_sugerido: Optional[Decimal] = None
    # Why it cannot be sold here; None when it can.
    motivo: Optional[str] = None
    # An invented one, to try the sale with (`services/trial_products`).
    trial: bool = False


class ElegidosIn(BaseModel):
    """The customer and the products chosen in a sale."""

    model_config = ConfigDict(extra="forbid")

    cust_id: Optional[Id] = None
    item_ids: list[Id] = Field(default_factory=list, max_length=200)


class AvisoPaseOut(BaseModel):
    texto: str
    # It is not a matter of seconds: nobody has to wait looking at it.
    demorado: bool


class PaseOut(BaseModel):
    """Only the ones that are not in Odoo yet; products by their id."""

    cliente: Optional[AvisoPaseOut] = None
    productos: dict[int, AvisoPaseOut] = {}


def _valor_valido(modo: Optional[str], valor: Optional[Decimal]) -> None:
    if (modo is None) != (valor is None):
        raise ValueError("Un precio lleva su modo y su valor.")
    if modo is None:
        return
    if modo == "markup":
        if not -100 < valor <= 100_000:
            raise ValueError("El markup tiene que ser mayor a -100 %.")
    elif not 0 < valor < 10**12 or valor != round(valor, 2):
        raise ValueError("El precio tiene que ser mayor a cero y con hasta dos decimales.")


class ShippingLineIn(BaseModel):
    """The price of the shipping, as the screen has it."""

    model_config = ConfigDict(extra="forbid")

    # With VAT. None: the one of the table.
    price: Optional[Price] = None
    waived: bool = False


class ShippingLineOut(ChargeOut):
    # Of the table for its zone and size, to go back to it.
    table_price: Optional[Decimal] = None
    # Its zone or size changed, and there is no price for the new ones.
    outdated: bool = False


class LineaIn(BaseModel):
    """A line as the screen has it. Its price is what was typed (`modo` and `valor`), or `linea_id`: that saved line's,
    with the cost it was saved with. None of them: it has no price yet."""

    model_config = ConfigDict(extra="forbid")

    item_id: Id
    cantidad: int = Field(ge=1, le=99_999)
    linea_id: Optional[Id] = None
    modo: Optional[Modo] = None
    valor: Optional[Valor] = None
    # The price of the whole order does not change it.
    fijo: bool = False
    # Only of the shipping's line, which is always a saved one. None: as it was saved.
    shipping: Optional[ShippingLineIn] = None

    @model_validator(mode="after")
    def _un_precio(self) -> LineaIn:
        _valor_valido(self.modo, self.valor)
        if self.linea_id is not None and self.modo is not None:
            raise ValueError("El precio es el guardado o uno nuevo, no los dos.")
        return self


class GlobalIn(BaseModel):
    """What was typed for the whole order: its total with or without IVA, or its markup."""

    model_config = ConfigDict(extra="forbid")

    modo: ModoPedido
    valor: Valor

    @model_validator(mode="after")
    def _posible(self) -> GlobalIn:
        _valor_valido(self.modo, self.valor)
        return self


class CalculoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lineas: list[LineaIn] = Field(max_length=200)
    pedido: Optional[GlobalIn] = None


class PedidoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pricing_cust_id: Id
    sm_id: Optional[Id] = None
    lineas: list[LineaIn] = Field(min_length=1, max_length=200)
    # The total the operator saw: with another one, nothing is saved.
    total: Decimal


class PedidoNuevoIn(PedidoIn):
    # The page's own key: the same one again is the same sale, whose answer was lost.
    request_key: Optional[UUID] = None


class PedidoCambioIn(PedidoIn):
    # What the screen had read: with another one, somebody else saved it meanwhile.
    actualizado_el: datetime


class IvaOut(BaseModel):
    tasa: Decimal
    importe: Decimal


class LineaCalculadaOut(BaseModel):
    """A line with its price in every way. No figure: it has no price, or it is a markup of a product without cost."""

    linea_id: Optional[int] = None
    modo: Optional[Modo] = None
    valor: Optional[Decimal] = None
    fijo: bool = False
    precio_neto: Optional[Decimal] = None
    precio_con_iva: Optional[Decimal] = None
    subtotal: Optional[Decimal] = None
    subtotal_con_iva: Optional[Decimal] = None
    # Only for who may see markups: the line's, whether it sells under cost, and why it cannot be typed.
    markup: Optional[Decimal] = None
    bajo_costo: bool = False
    motivo_markup: Optional[str] = None
    shipping: Optional[ShippingLineOut] = None


class CalculoOut(BaseModel):
    lineas: list[LineaCalculadaOut]
    neto: Decimal
    iva: list[IvaOut]
    total: Decimal
    # The order's, on its totals; `sin_costo`: the products it leaves out.
    markup: Optional[Decimal] = None
    sin_costo: list[str] = []


class LineaOut(BaseModel):
    id: int
    item_id: int
    codigo: Optional[str] = None
    descripcion: str
    cantidad: int
    # What was typed; a markup shows as its price without IVA to who may not see it.
    modo: Optional[Modo] = None
    valor: Optional[Decimal] = None
    fijo: bool = False
    # Rounded, to be shown: the invoice uses all its decimals.
    precio_neto: Decimal
    precio_con_iva: Decimal
    iva: Decimal
    # What it is, when it charges a shipment.
    shipping: Optional[ChargeOut] = None
    subtotal: Decimal
    subtotal_con_iva: Decimal


class FacturaResumenOut(BaseModel):
    """The newest invoice of a sale, for its badge in the list."""

    estado: str
    sin_respuesta: bool
    necesita_persona: bool
    ambiente: Optional[str] = None
    letra: Optional[str] = None
    numero: Optional[str] = None
    acreditada: bool = False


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
    factura: Optional[FacturaResumenOut] = None
    creado_por: Optional[str] = None
    creado_el: datetime
    actualizado_el: datetime


class ShipmentSummaryOut(BaseModel):
    """The shipment of a sale, for its row in the list."""

    status: str
    # Why it was taken out of circulation, when none of them is in it.
    flag: Optional[str] = None
    count: int


class PedidoListadoOut(PedidoOut):
    state: SaleState
    shipment: Optional[ShipmentSummaryOut] = None


class PedidosOut(BaseModel):
    """A page of the list. What each figure counts: `services/sales_list`."""

    total: int
    counts: dict[SaleState, int]
    # The ones to filter by. Empty for who only sees their own.
    sellers: list[VendedorOut]
    # Whether there are shipments to show: they are switched on, or there is one from before.
    with_shipments: bool
    pedidos: list[PedidoListadoOut]
