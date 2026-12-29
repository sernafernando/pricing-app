"""Schemas of the bonus API (`/api/sell-in/bonos`), sell-in-sell-out T3c-3 (scopes and % in T3e-3).

Only the shape is validated here; the rules (each scope carries its own field
and it reaches something, a positive amount or a percentage in (0, 100], the
date range) live in `app.services.sell_in.bonos_crud.validar`, so they come
back as a 422 with one readable Spanish message. `monto_unit` and `porcentaje`
are bounded to their columns (NUMERIC(18, 2) and NUMERIC(7, 4)): more decimals
are rejected, never rounded. A body without `alcance`/`tipo` is a brand bonus
per unit, as before.

`modelos` takes item ids (as before) or objects `{item_id, monto_unit?,
porcentaje?}` (T23a): a model's own value of the bonus's kind replaces the
bonus's for it, bounded like the bonus's own field. A bare id on an edit keeps
the value the model had stored; an object's values are what is stored.

`tope_unidades` and `tope_monto` (T24) are the bonus's one cap shared by every
product and operation it reaches, in invoiced units and in its own currency
(`tope_monto` bounded like `monto_unit`). On an edit, a cap field left out of
the body keeps what was stored and an explicit null removes it, so a client that
does not know about caps never drops one. The response adds what is left of
each cap (never below zero; None without that cap).

`base` (T25d) is 'factura' (invoiced purchases, by invoice date) or
'costo_venta' (a % of the product's costo SI, or an amount per unit never
above it, taken off the purchase invoices of its period; no purchase of its
own); it is set on create
and never changes. `incluye_iva` (S33) only exists on a cost bonus; left out
on an edit, the stored one stays.
`offset_origen_id` is read-only (set by the offsets migration script).

`grupos` and `items` (sell in factura items, design §3) exist only on an invoice bonus: its item list. A group has a
`nombre` (unique in the bonus), a `tipo` (`porcentaje` | `por_unidad` | `monto_total`), its `valor` and, for a total,
its `reparto_criterio`. An item is at most one of: its own `porcentaje` or `monto_unit` (either kind, whatever the
bonus's), a member of a `grupo` (by name), or `sin_descuento`; none of them takes the bonus's value. With items the
bonus reaches only them; without, its whole invoice as before. On an edit, both left out keep the stored list.

`tipo = 'monto_total'` (tactical monto total S4) is a cost bonus whose ARS `monto_total` (> 0) is split across its
products by `reparto_criterio` (`iguales` | `unidades` | `costo`, sell out's); it takes no `monto_unit`,
`porcentaje`, cap nor model value. The response adds `repartos`, its fixed per-product shares (`iguales` / `costo`;
empty for `unidades` and any other kind).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional, Union, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from app.schemas.sell_out import RepartoCriterio  # the same split criteria as sell out's

Moneda = Literal["ARS", "USD"]
Estado = Literal["activa", "anulada", "pendiente"]  # `pendiente`: waits for approval (tacticals approval)
Alcance = Literal["marca", "categoria", "modelos", "factura"]
TipoBono = Literal["por_unidad", "porcentaje", "monto_total"]
BaseBono = Literal["factura", "costo_venta"]
# The one spelling of each base, shared by the services (T25d).
BASE_FACTURA, BASE_COSTO_VENTA = get_args(BaseBono)

MARCA_MAX = 100  # productos_erp.marca is VARCHAR(100)
CATEGORIA_MAX = 100  # productos_erp.categoria is VARCHAR(100)
MODELOS_MAX = 500
MOTIVO_MAX = 500  # `auditoria.comentario` is VARCHAR(500)


class SellInBonoMontoOut(BaseModel):
    moneda: Moneda
    monto: Decimal


class AmountOwedRowOut(BaseModel):
    """Units, purchased total and amount owed of one part of a cost bonus, in one currency (`sell_in.amount_owed`)."""

    units: int
    purchased: Decimal
    owed: Decimal


class AmountOwedCurrencyOut(AmountOwedRowOut):
    currency: Moneda


class AmountOwedPartOut(BaseModel):
    """One row per product currency (never added across currencies) and the ARS total, each document at its rate."""

    by_currency: list[AmountOwedCurrencyOut]
    ars: AmountOwedRowOut


class AmountOwedOut(BaseModel):
    """What the supplier owes for a cost bonus (owner 18/12): the period's invoices less its credit notes (`net`), and
    the stock on hand on its first day, apart and never owed."""

    invoices: AmountOwedPartOut
    credit_notes: AmountOwedPartOut
    net: AmountOwedPartOut
    stock_on_hand: AmountOwedPartOut


# A model's own value fits its `sell_in_bono_items` column: (field, label, max digits, decimal places).
_VALORES_MODELO = (("monto_unit", "El monto por unidad", 18, 2), ("porcentaje", "El porcentaje", 7, 4))


class SellInBonoModeloIn(BaseModel):
    """A model with its own value (T23a); neither: the bonus's. An unknown key is refused (`extra='forbid'`):
    a typo must not fall back to the bonus value silently."""

    model_config = ConfigDict(extra="forbid")

    item_id: int = Field(ge=-(2**31), le=2**31 - 1)  # INTEGER, like a sell-out campaign's product
    monto_unit: Optional[Decimal] = None
    porcentaje: Optional[Decimal] = None

    @model_validator(mode="after")
    def _cabe_en_su_columna(self) -> "SellInBonoModeloIn":
        """Digits and decimals of each value, with a message naming the model."""
        for campo, etiqueta, digitos, decimales in _VALORES_MODELO:
            valor = getattr(self, campo)
            if valor is None or not valor.is_finite():
                continue
            exponente = valor.normalize().as_tuple().exponent
            if exponente < -decimales:
                raise ValueError(f"{etiqueta} del modelo {self.item_id} admite hasta {decimales} decimales")
            if len(valor.quantize(Decimal(1).scaleb(-decimales)).as_tuple().digits) > digitos:
                raise ValueError(f"{etiqueta} del modelo {self.item_id} tiene demasiados dígitos")
        return self


class SellInBonoModeloOut(BaseModel):
    item_id: int
    codigo: Optional[str]  # None when the catalog no longer has the item
    descripcion: Optional[str]
    monto_unit: Optional[Decimal] = None  # the model's own value; None: the bonus's
    porcentaje: Optional[Decimal] = None


GRUPOS_MAX = 100
GRUPO_NOMBRE_MAX = 60  # sell_in_bono_grupos.nombre is VARCHAR(60)
TipoGrupo = Literal["porcentaje", "por_unidad", "monto_total"]


class SellInBonoGrupoIn(BaseModel):
    """A group of an invoice bonus's items with its own value (sell in factura items). Only the shape here; the rules
    (a positive value, a % up to 100, 2 decimals for money, the criterion of a total) live in `bonos_crud`."""

    model_config = ConfigDict(extra="forbid")

    nombre: str = Field(max_length=GRUPO_NOMBRE_MAX)
    tipo: TipoGrupo
    valor: Decimal = Field(max_digits=18, decimal_places=4)
    reparto_criterio: Optional[RepartoCriterio] = None


class SellInBonoItemFacturaIn(BaseModel):
    """An item of an invoice bonus's list: at most one of its own `porcentaje` / `monto_unit`, a `grupo` (a group's
    name) or `sin_descuento`; none: the bonus's value (nothing when it has none)."""

    model_config = ConfigDict(extra="forbid")

    item_id: int = Field(ge=-(2**31), le=2**31 - 1)
    porcentaje: Optional[Decimal] = Field(default=None, max_digits=7, decimal_places=4)
    monto_unit: Optional[Decimal] = Field(default=None, max_digits=18, decimal_places=2)
    grupo: Optional[str] = Field(default=None, max_length=GRUPO_NOMBRE_MAX)
    sin_descuento: bool = False


class SellInBonoGrupoOut(BaseModel):
    nombre: str
    tipo: TipoGrupo
    valor: Decimal
    reparto_criterio: Optional[RepartoCriterio] = None


class SellInBonoItemFacturaOut(BaseModel):
    item_id: int
    codigo: Optional[str] = None  # None when the catalog no longer has the item
    descripcion: Optional[str] = None
    porcentaje: Optional[Decimal] = None
    monto_unit: Optional[Decimal] = None
    grupo: Optional[str] = None
    sin_descuento: bool = False
    cuota: Optional[Decimal] = None  # its fixed share of an `iguales` / `costo` group total, set when saved


class SellInBonoRepartoOut(BaseModel):
    """A product's fixed share of a `monto_total` bonus (ARS)."""

    item_id: int
    codigo: Optional[str]  # None when the catalog no longer has the item
    descripcion: Optional[str]
    monto: Decimal


class SellInBonoIn(BaseModel):
    """Create, and full replace on edit."""

    alcance: Alcance = "marca"
    marca: Optional[str] = Field(default=None, max_length=MARCA_MAX)
    categoria: Optional[str] = Field(default=None, max_length=CATEGORIA_MAX)
    # Item ids, or objects with a model's own value; a bare id on an edit keeps the stored value.
    modelos: list[Union[int, SellInBonoModeloIn]] = Field(default_factory=list, max_length=MODELOS_MAX)
    pedido_id: Optional[int] = None  # the Compras operation of an invoice bonus
    # An invoice bonus's item list (sell in factura items); both left out on an edit: the stored list stays.
    grupos: list[SellInBonoGrupoIn] = Field(default_factory=list, max_length=GRUPOS_MAX)
    items: list[SellInBonoItemFacturaIn] = Field(default_factory=list, max_length=MODELOS_MAX)
    tipo: TipoBono = "por_unidad"
    monto_unit: Optional[Decimal] = Field(default=None, max_digits=18, decimal_places=2)  # per unit, in `moneda`
    porcentaje: Optional[Decimal] = Field(default=None, max_digits=7, decimal_places=4)  # of the invoiced net
    # `monto_total` only, and required there: the ARS total and how it is split across the bonus's products.
    monto_total: Optional[Decimal] = Field(default=None, max_digits=18, decimal_places=2)
    reparto_criterio: Optional[RepartoCriterio] = None
    moneda: Moneda
    fecha_desde: date  # supplier invoice date, inclusive
    fecha_hasta: date  # inclusive
    descripcion: Optional[str] = None
    # One cap shared by everything the bonus reaches (T24); left out on an edit: the stored one stays.
    tope_unidades: Optional[int] = Field(default=None, le=2**31 - 1)  # invoiced units, INTEGER
    tope_monto: Optional[Decimal] = Field(default=None, max_digits=18, decimal_places=2)  # in `moneda`
    # T25d: set on create only; left out on an edit, the stored ones stay (`base` never changes).
    base: BaseBono = BASE_FACTURA
    incluye_iva: bool = False  # the loaded % includes VAT (S33); only on a 'costo_venta' bonus
    # T27b (S36): stacks with the other bonuses on the same product and dates (sell out's meaning); left out on an
    # edit, the stored one stays.
    acumulable: bool = True

    @field_validator("tope_unidades", mode="before")
    @classmethod
    def _unidades_no_booleano(cls, valor):
        """Lax mode would read `true` as 1 unit: a cap must be a number."""
        if isinstance(valor, bool):
            raise ValueError("El tope de unidades tiene que ser un número entero")
        return valor


class SellInBonoAnularIn(BaseModel):
    motivo: Optional[str] = Field(default=None, max_length=MOTIVO_MAX)


class SellInBonoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    alcance: Alcance
    marca: Optional[str]
    categoria: Optional[str]
    modelos: list[SellInBonoModeloOut]
    pedido_id: Optional[int]
    pedido_numero: Optional[str]
    # An invoice bonus's item list (sell in factura items); empty: none (its whole invoice, or another scope).
    grupos: list[SellInBonoGrupoOut] = Field(default_factory=list)
    items: list[SellInBonoItemFacturaOut] = Field(default_factory=list)
    tipo: TipoBono
    monto_unit: Optional[Decimal]
    porcentaje: Optional[Decimal]
    monto_total: Optional[Decimal] = None
    reparto_criterio: Optional[RepartoCriterio] = None
    repartos: list[SellInBonoRepartoOut] = Field(default_factory=list)
    moneda: Moneda
    fecha_desde: date
    fecha_hasta: date
    descripcion: Optional[str]
    estado: Estado
    usuario_id: int
    tactical_id: Optional[int] = None  # a tactical's line: approved with its tactical, never alone
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    # What the worker generated from it so far: active purchases, their units and amount, in `moneda_generado` (the
    # one currency it generated in: a cost % in its products' cost currency, a purchase in its invoice's, sell in
    # incident S1/S3; `moneda` when it generated in several or none); `montos_generados` per currency.
    compras_activas: int
    unidades: int
    monto_generado: Decimal
    moneda_generado: Optional[Moneda] = None
    montos_generados: list[SellInBonoMontoOut]
    # The shared cap (T24) and what is left of it after `unidades` / `monto_generado`; None: no such cap.
    tope_unidades: Optional[int]
    tope_monto: Optional[Decimal]
    tope_unidades_restantes: Optional[int]
    tope_monto_restante: Optional[Decimal]
    # T25d: a 'costo_venta' bonus's `unidades` / `monto_generado` (in its currency) are what costo SI took off the
    # invoices of its period (T5 PR B, L26), and `compras_activas` is 0.
    base: BaseBono
    incluye_iva: bool
    acumulable: bool
    offset_origen_id: Optional[int]
    # A 'costo_venta' bonus's purchased total and amount owed (owner 18/12); None on any other bonus.
    amount_owed: Optional[AmountOwedOut] = None

    # No return annotation on purpose: a `-> dict` would publish this model's OpenAPI response schema as a bare
    # object; without one, pydantic keeps the model's own fields.
    @model_serializer(mode="wrap")
    def _sin_monto_total(self, handler: SerializerFunctionWrapHandler):
        """Only a `monto_total` bonus carries its total, criterion and shares, and only an invoice bonus with an item
        list its groups and items: every other bonus's response stays exactly as it was."""
        salida = handler(self)
        if self.tipo != "monto_total":
            for clave in ("monto_total", "reparto_criterio", "repartos"):
                salida.pop(clave, None)
        # Same for an invoice bonus's item list (sell in factura items): a bonus without one reads as before.
        if not self.grupos and not self.items:
            salida.pop("grupos", None)
            salida.pop("items", None)
        # Only a cost bonus carries what its supplier owes (owner 18/12): any other bonus reads as before.
        if self.amount_owed is None:
            salida.pop("amount_owed", None)
        return salida


class SellInBonoListOut(BaseModel):
    items: list[SellInBonoOut]
    total: int
    page: int
    page_size: int


ALCANCE_LIMITE = 20  # rows per group of the bonus panel (`GET /{id}/alcance`), by default
ALCANCE_LIMITE_MAX = 100


class SellInBonoAlcanzadaOut(BaseModel):
    """An active purchase the worker generated for the bonus."""

    compra_id: int
    pedido_id: Optional[int]
    numero: Optional[str]
    proveedor_nombre: Optional[str]
    numero_factura: Optional[str]
    fecha_factura: Optional[date]
    unidades: int
    monto: Decimal
    moneda: Moneda


class SellInBonoPedidoOut(BaseModel):
    """A Compras operation of the bonus's scope that the bonus does not reach (yet)."""

    pedido_id: int
    numero: str
    proveedor_nombre: Optional[str]
    numero_factura: Optional[str]
    fecha_factura: Optional[date]
    unidades: int  # pending: received units; out of range / not applied: invoiced units (only the scope's)


class SellInBonoSinAplicarOut(SellInBonoPedidoOut):
    """An operation of the scope invoiced inside the range that produced no active purchase, and why."""

    motivo: str  # the worker's queued error, "Sin líneas de ... en la factura", or "En cola"
    intentos: Optional[int]  # the worker's attempts when its key is queued, else None
    es_error: bool  # True when `motivo` is the worker's error, not a status


class SellInBonoSinAplicarListOut(BaseModel):
    total: int
    items: list[SellInBonoSinAplicarOut]


class SellInBonoAlcanzadasOut(BaseModel):
    total: int
    items: list[SellInBonoAlcanzadaOut]


class SellInBonoPedidosOut(BaseModel):
    total: int
    items: list[SellInBonoPedidoOut]


class SellInBonoAlcanceOut(BaseModel):
    limite: int
    alcanzadas: SellInBonoAlcanzadasOut
    pendientes: SellInBonoPedidosOut
    fuera_de_rango: SellInBonoPedidosOut
    sin_aplicar: SellInBonoSinAplicarListOut
