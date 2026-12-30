"""Markup of ONE publication unit, with the Productos maths (pure).

`unit_markup` prices a Mercado Libre publication at its current price on the list
ML charges it (`pricelist_resolver`), through the very same pure functions the
Productos listing calls, in the same order and with the same `constantes`:
commission lookup (`PricingContext.comision`), `calcular_comision_ml_total`,
`resolve_envio`, `calcular_limpio`, `calcular_markup`. There is no parallel
formula here.

Two rules that differ from Productos on purpose:

* No cost means no markup. `calcular_markup` returns 0 when the cost is 0, which
  would read as "break even"; a publication without a usable cost answers
  `None` with reason `sin_costo`.
* The shipping cost is always resolved first (`resolve_envio`) and handed to
  `calcular_limpio` already resolved; `db` is never passed, so nothing here can
  open a query.

The caller extracts `UnitInputs` (SQL) and the real shipping costs
(`envio_real_by_item`, one batch per request); this module does no I/O.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Mapping, Optional, Sequence

from app.services.ml_publications.pricelist_resolver import resolve_pricelist
from app.services.pricing_calculator import calcular_comision_ml_total, calcular_limpio, calcular_markup, moneda_de
from app.services.pricing_columns import campo_for_pricelist, cuotas_for_pricelist
from app.services.pricing_context import ENVIO_REAL, PricingContext, resolve_envio, resolve_envio_source

logger = logging.getLogger(__name__)

REASON_OK = "ok"
REASON_SIN_VINCULO = "sin_vinculo"
REASON_SIN_COSTO = "sin_costo"
REASON_SIN_COSTO_TP = "sin_costo_tp"  # "Costos TP" on: a TP store publication whose product has no Costo TP
REASON_COSTO_TP_NO_LEIDO = "costo_tp_no_leido"  # the same, but the Costo TP could not be read
REASON_SIN_COMISION = "sin_comision"
REASON_SIN_PRECIO = "sin_precio"
REASON_ADS_SIN_VENTAS = "ads_sin_ventas"  # Ads cost but no units sold: no per-unit cost to apply

SOURCE_SALE_PRICE = "sale_price"
SOURCE_ITEM_PRICE = "item_price"
SOURCE_PRODUCTOS_FALLBACK = "productos_fallback"
SOURCE_PROMO = "promo"


@dataclass(frozen=True)
class UnitInputs:
    """Everything `unit_markup` needs about one publication unit, already extracted."""

    item_id: str
    listing_type_id: Optional[str]
    tags: Sequence[str]
    sale_terms_campaign: Optional[str]
    sale_price: Optional[float]  # fetched `sale_price.amount`; None when absent or failed
    item_price: Optional[float]  # `ml_items.price`
    # `ProductoPricing` price columns of the linked product, keyed by column name.
    fallback_prices: Mapping[str, Optional[float]] = field(default_factory=dict)
    # Linked catalog product; `producto_item_id` None means "no link".
    producto_item_id: Optional[int] = None
    costo: Optional[float] = None
    moneda_costo: Optional[str] = None
    iva: float = 21.0
    envio: Optional[float] = None
    subcategoria_id: Optional[int] = None
    # Revenue of the promo ML applies now (offer price + ML co-funding, `ingreso_promo_activa`); None without one.
    promo_revenue: Optional[float] = None
    # The USD rate the costo SI reader found for a USD cost (`costo_si_tipo_cambio`: `tipo_cambio`, else the ERP's,
    # interfaz §7); None for ARS or when it found none. Used only when the screen's own rate is missing.
    tipo_cambio: Optional[float] = None
    # Why the unit has no markup when it has no cost ("Costos TP": which cost is missing).
    reason_sin_costo: str = REASON_SIN_COSTO
    # The rate a USD Costo TP was converted to pesos with ("Costos TP"): ahead of the screen's, so the markup is over
    # the very pesos its cell shows. None for a costo SI.
    tipo_cambio_costo_tp: Optional[float] = None


@dataclass(frozen=True)
class UnitMarkup:
    value: Optional[float]  # percent; None whenever it cannot be computed (never 0 for "unknown")
    reason: str
    limpio: Optional[float]
    costo_ars: Optional[float]
    price: Optional[float]
    source: Optional[str]
    pricelist_id: Optional[int]


def _unusable(reason: str, *, pricelist_id: Optional[int] = None) -> UnitMarkup:
    return UnitMarkup(None, reason, None, None, None, None, pricelist_id)


_UNLINKED = _unusable(REASON_SIN_VINCULO)  # the unit of a variation with nothing to price it by


def _positive(value: Optional[float]) -> bool:
    return value is not None and value > 0


def _pick_price(inputs: UnitInputs, pricelist_id: int) -> tuple[Optional[float], Optional[str]]:
    """Active promo's revenue > sale_price > item_price > Productos price of the resolved list > nothing.

    With a promo ML applies, what the publication earns is its offer price plus ML's co-funding (the panel's
    "Activa ahora"), not the buyer's price alone."""
    if _positive(inputs.promo_revenue):
        return float(inputs.promo_revenue), SOURCE_PROMO
    if _positive(inputs.sale_price):
        return float(inputs.sale_price), SOURCE_SALE_PRICE
    if _positive(inputs.item_price):
        return float(inputs.item_price), SOURCE_ITEM_PRICE
    campo = campo_for_pricelist(pricelist_id)
    fallback = inputs.fallback_prices.get(campo) if campo else None
    if _positive(fallback):
        return float(fallback), SOURCE_PRODUCTOS_FALLBACK
    return None, None


@dataclass(frozen=True)
class UnitBreakdown:
    """The intermediate figures of one priced unit, what `unit_markup` computed on the way to its value (the detail
    panel shows them). `comision_pct` is the base commission of the grupo plus the installments surcharge,
    `comision_total` the amount (commission, tier and "varios"), `limpio` the net after VAT, shipping and
    commission; `installments` is None for the classic list."""

    price: float
    price_source: str
    pricelist_id: int
    installments: Optional[int]
    comision_pct: float
    comision_total: float
    costo_envio: float
    envio_source: str
    limpio: float
    costo_ars: float
    markup: float
    # S10: the cost in its own currency and the rate `costo_ars` was converted with (None for an ARS cost), so the
    # panel shows the cost, and its cost with sell in, in that currency without a second rate.
    costo: Optional[float] = None
    moneda_costo: str = "ARS"
    tipo_cambio: Optional[float] = None


def usd_rate(ctx: PricingContext, inputs: UnitInputs) -> Optional[float]:
    """The rate a USD unit cost converts at: a Costo TP's own, else the screen's (`ctx`, the rest of it converts at it),
    else the costo SI reader's; None for an ARS cost or when none has one."""
    if moneda_de(inputs.moneda_costo) != "USD":
        return None
    return inputs.tipo_cambio_costo_tp or ctx.tipo_cambio_usd or inputs.tipo_cambio or None


@lru_cache(maxsize=4096)
def _log_no_rate(producto_item_id: Optional[int], item_id: str, day: date) -> None:
    """Once per publication and day, not once per unit priced: a set-wide sort without any USD rate would log every
    unit of every request."""
    logger.warning(
        "costo SI: no USD rate for item %s (publication %s): its cost in pesos is unknown", producto_item_id, item_id
    )


def costo_en_pesos(ctx: PricingContext, inputs: UnitInputs) -> Optional[float]:
    """The unit cost (costo SI in the product's currency, L18) in pesos; None when unknown: no cost, or a USD cost
    with no rate at all (interfaz §7: NULL stays NULL and is logged), never the USD figure taken as pesos."""
    if inputs.costo is None:
        return None
    if moneda_de(inputs.moneda_costo) != "USD":
        return float(inputs.costo)
    rate = usd_rate(ctx, inputs)
    if not rate:
        _log_no_rate(inputs.producto_item_id, inputs.item_id, ctx.hoy)
        return None
    return float(inputs.costo) * float(rate)


def _evaluate(
    ctx: PricingContext,
    inputs: UnitInputs,
    envio: Mapping[int, float],
    *,
    detail: bool = False,
    envio_propio: Optional[float] = None,
) -> tuple[UnitMarkup, Optional[UnitBreakdown]]:
    """The single pipeline behind both answers: the unit's markup and, with `detail`, its breakdown (the list
    never asks for it, so its path builds nothing extra).

    `envio_propio` is the publication's own real shipping cost: when present it wins over the product's MAX
    (`envio`) and the ERP fallback."""
    if inputs.producto_item_id is None:
        return _unusable(REASON_SIN_VINCULO), None
    if not _positive(inputs.costo):
        return _unusable(inputs.reason_sin_costo), None

    resolution = resolve_pricelist(inputs.listing_type_id, inputs.tags, inputs.sale_terms_campaign)
    if resolution.pricelist_id is None:
        return _unusable(resolution.reason), None
    pricelist_id = resolution.pricelist_id

    grupo_id = ctx.grupo_of(inputs.subcategoria_id)
    comision_base = ctx.comision(pricelist_id, grupo_id)
    if not comision_base:
        return _unusable(REASON_SIN_COMISION, pricelist_id=pricelist_id), None

    price, source = _pick_price(inputs, pricelist_id)
    if price is None:
        return _unusable(REASON_SIN_PRECIO, pricelist_id=pricelist_id), None

    costo_ars = costo_en_pesos(ctx, inputs)
    if costo_ars is None:  # a USD cost with no rate: unknown in pesos (interfaz §7)
        return _unusable(inputs.reason_sin_costo), None
    comisiones = calcular_comision_ml_total(price, comision_base, inputs.iva, constantes=ctx.constantes)
    if envio_propio is not None:  # the publication's own real cost
        costo_envio, envio_source = envio_propio, (ENVIO_REAL if detail else None)
    elif detail:  # the one resolution, with where the figure came from
        costo_envio, envio_source = resolve_envio_source(
            ctx, envio, inputs.producto_item_id, inputs.envio or 0, grupo_id, price
        )
    else:
        costo_envio, envio_source = (
            resolve_envio(ctx, envio, inputs.producto_item_id, inputs.envio or 0, grupo_id, price),
            None,
        )
    limpio = calcular_limpio(price, inputs.iva, costo_envio, comisiones["comision_total"], constantes=ctx.constantes)
    # costo_ars > 0 here (costo was checked and conversion only multiplies), so the
    # `calcular_markup` zero-cost branch cannot be reached.
    value = calcular_markup(limpio, costo_ars) * 100
    unit = UnitMarkup(value, REASON_OK, limpio, costo_ars, price, source, pricelist_id)
    if not detail:
        return unit, None
    breakdown = UnitBreakdown(
        price=price,
        price_source=source,
        pricelist_id=pricelist_id,
        installments=cuotas_for_pricelist(pricelist_id),
        comision_pct=comision_base,
        comision_total=comisiones["comision_total"],
        costo_envio=costo_envio,
        envio_source=envio_source,
        limpio=limpio,
        costo_ars=costo_ars,
        markup=value,
        costo=float(inputs.costo),
        moneda_costo=moneda_de(inputs.moneda_costo),
        tipo_cambio=usd_rate(ctx, inputs),
    )
    return unit, breakdown


def unit_markup(
    ctx: PricingContext, inputs: UnitInputs, envio: Mapping[int, float], *, envio_propio: Optional[float] = None
) -> UnitMarkup:
    """Markup (percent) of one publication unit.

    `envio` is `envio_real_by_item` (real shipping cost by the linked product's `item_id`),
    the mapping `resolve_envio` consumes. `envio_propio`, the publication's own real cost, wins over it.
    """
    return _evaluate(ctx, inputs, envio, envio_propio=envio_propio)[0]


def unit_breakdown(
    ctx: PricingContext, inputs: UnitInputs, envio: Mapping[int, float], *, envio_propio: Optional[float] = None
) -> Optional[UnitBreakdown]:
    """The figures behind `unit_markup(ctx, inputs, envio, envio_propio=...)`, or None when that unit has no value."""
    return _evaluate(ctx, inputs, envio, detail=True, envio_propio=envio_propio)[1]


@dataclass(frozen=True)
class PublicationMarkup:
    """Markup of a whole publication: one resolved `UnitMarkup` per variation plus the summary.

    `worst` (the lowest value) drives sorting and `any_negative` drives the negative filter
    (addendum decision 5). `partial` counts variations without a value when at least one has one.
    """

    variations: tuple[UnitMarkup, ...]
    value_min: Optional[float]
    value_max: Optional[float]
    worst: Optional[float]
    any_negative: bool
    partial: int
    reason: str

    @property
    def is_range(self) -> bool:
        return self.value_min is not None and self.value_min != self.value_max


def summarize(variations: Sequence[UnitMarkup]) -> PublicationMarkup:
    """Range, worst and any-negative over the variations that have a value."""
    if len(variations) == 1:  # no variations: the one unit is the whole publication (the common case, no passes)
        only = variations[0]
        value = only.value
        if value is not None:
            return PublicationMarkup(tuple(variations), value, value, value, value < 0, 0, REASON_OK)
        return PublicationMarkup(tuple(variations), None, None, None, False, 0, only.reason)
    values = [v.value for v in variations if v.value is not None]
    if not values:
        concrete = [v.reason for v in variations if v.reason != REASON_SIN_VINCULO]
        return PublicationMarkup(
            tuple(variations), None, None, None, False, 0, concrete[0] if concrete else REASON_SIN_VINCULO
        )
    return PublicationMarkup(
        tuple(variations),
        min(values),
        max(values),
        min(values),
        any(v < 0 for v in values),
        len(variations) - len(values),
        REASON_OK,
    )


def aggregate_publication(
    item_unit: Optional[UnitMarkup], variation_units: Sequence[Optional[UnitMarkup]]
) -> PublicationMarkup:
    """Aggregate the variations of one publication.

    `item_unit` is the item-level unit (variation 0) and `variation_units` one entry per variation
    (`None` when that variation has no link of its own). A variation without its own unit falls
    back to the item-level one, else it is `sin_vinculo`. With no variations the item-level unit is
    the whole publication.
    """
    if not variation_units:
        return summarize([item_unit or _UNLINKED])
    return summarize([own or item_unit or _UNLINKED for own in variation_units])
