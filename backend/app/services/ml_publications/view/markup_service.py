"""The markup of a page or of a whole filtered set of publications (design §4.4).

One entry point, `compute_markups`, for both paths:

* page path: `item_ids` (the rows of a page, or the publications of a tree level's nodes): the inputs of those
  publications only;
* set-wide path: `f` (a PM-resolved filter): the inputs of every publication of the filtered set, for sorting
  and filtering by markup.

Either way the cost is a fixed number of statements: three or four for the inputs (`markup_inputs`), one shipping read
(`resolver_costos_envio_mlas`, once per request: the MAX of the distinct priceable products and the own
cost of each priceable publication, which wins over that MAX) and the pricing context
(`build_pricing_context`, built by the caller or here), then a Python loop over the pure functions
(`markup.unit_markup`, `markup.aggregate_publication`). Nothing here names the product catalog.

`db` reads the publication store; `pricing_db` reads the pricing tables, the shipping history and the sales (in
production both are the application session).
"""

from __future__ import annotations

import gc
import logging
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Iterable, Iterator, Mapping, Optional, Sequence

from sqlalchemy.orm import Session

from app.services.envio_real_service import CostosEnvio, resolver_costos_envio_mlas
from app.services.ml_publications.view.ads import AdsCostProvider, ads_row, apply_ads
from app.services.ml_publications.view.costo_tp import CostosTp, PublicacionTp
from app.services.ml_publications.view.filters import MarkupFilter, PublicationFilter
from app.services.ml_publications.view.markup import (
    PublicationMarkup,
    UnitBreakdown,
    UnitInputs,
    aggregate_publication,
    summarize,
    unit_breakdown,
    unit_markup,
)
from app.services.ml_publications.view.markup_inputs import PublicationInputs, fetch_inputs
from app.services.ml_publications.view.units_sold import UnitsSoldProvider
from app.services.pricing_context import PricingContext, build_pricing_context

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AdsPlan:
    """Ads to apply to the markup: the cost provider, the formula (`view.ads_formula`) and the period whose cost
    is spread over the units sold in that same period."""

    provider: AdsCostProvider
    formula: str
    date_from: date
    date_to: date
    units: UnitsSoldProvider = field(default_factory=UnitsSoldProvider)


@dataclass(frozen=True)
class MarkupQuery:
    """What a list request asks of the markup: the session the pricing tables are read through, the `markup_*`
    filter and the Ads to apply, if any. Its presence means the caller may see margins
    (`ml_metricas.ver_ganancia`)."""

    pricing_db: Session
    filter: MarkupFilter = MarkupFilter()
    ads: Optional[AdsPlan] = None
    tp: Optional[CostosTp] = None  # "Costos TP" on: the TP store's publications over their Costo TP


@dataclass(frozen=True)
class MarkupStats:
    """What a request computed: publications with a value, why the others have none, and the time it took."""

    computed: int
    null_by_reason: Mapping[str, int]
    ms: float


@dataclass(frozen=True)
class AdsView:
    """The Ads figures of one publication (the amount is kept when there is no per-unit cost to apply)."""

    state: str
    amount: Optional[float]
    units: int
    per_unit: Optional[float]


@dataclass(frozen=True)
class ItemMarkup:
    """`markup.variations[n]` is the unit of variation `variation_ids[n]` (both empty when the publication has no
    variations: the item-level unit is then the whole publication)."""

    markup: PublicationMarkup
    ads: Optional[AdsView] = None
    variation_ids: tuple[int, ...] = ()
    # the linked product of each unit of `markup.variations` (a variation with no link of its own: the item-level's)
    unit_products: tuple[Optional[int], ...] = ()
    tp: Optional[PublicacionTp] = None  # priced over the Costo TP ("Costos TP" on, a TP store publication)


def product_markup(item: ItemMarkup, product: int) -> PublicationMarkup:
    """The markup of the publication's units linked to `product`: a publication whose variations are different
    products is, for each product, only its own units (a product never shows a sibling variation's margin). Every
    unit `product`'s: the publication's own markup, untouched (Ads included). None of them (an item-level link whose
    variations are another product): no value, never the sibling's."""
    units = item.markup.variations
    if len(item.unit_products) != len(units) or all(linked == product for linked in item.unit_products):
        return item.markup
    return summarize([unit for unit, linked in zip(units, item.unit_products) if linked == product])


def _unit_products(inputs: PublicationInputs) -> tuple[Optional[int], ...]:
    if not inputs.variation_units:
        return (inputs.item_unit.producto_item_id,)
    return tuple((unit or inputs.item_unit).producto_item_id for unit in inputs.variation_units)


@dataclass(frozen=True)
class MarkupResult:
    items: Mapping[str, ItemMarkup]
    stats: MarkupStats
    ads_failed: bool = False  # the Ads provider raised: the figures are the plain markup


@dataclass(frozen=True)
class NodeMarkup:
    """What a node of the Agrupado tree shows of the markup (owner decision 7): the publications with ANY negative
    variation and the range of the markups of its publications. There is no average, and no Ads sum."""

    negative_count: int
    markup_min: Optional[float]  # None when no publication of the node has a value
    markup_max: Optional[float]


def aggregate_nodes(
    items: Mapping[str, ItemMarkup],
    members: Iterable[tuple[str, str]],
    products: bool = False,
    product: Optional[int] = None,
) -> dict[str, NodeMarkup]:
    """`node key -> NodeMarkup` from the publications' markup (`compute_markups`, Ads applied when asked) and the
    `(item_id, node key)` pairs naming the node of each publication. A publication counts as negative exactly when
    `/items?markup_neg=true` would list it, and its units all enter the range (`value_min` / `value_max` span every
    variation with a value). A node only of publications without a value has a null range. `products`: the nodes
    are products (each reads its own units); `product`: every node is below that product (families, lone
    publications), so each reads that product's units, as `/items?producto=` does."""
    negative: dict[str, int] = {}
    low: dict[str, float] = {}
    high: dict[str, float] = {}
    for item_id, key in members:
        item = items.get(item_id)
        negative.setdefault(key, 0)
        if item is None:
            continue
        # a product node reads only the publication's units of that product (`product_markup`)
        if product is not None:
            markup = product_markup(item, product)
        elif products and key.isdigit():
            markup = product_markup(item, int(key))
        else:
            markup = item.markup
        negative[key] += markup.any_negative
        if markup.value_min is not None and markup.value_max is not None:
            low[key] = min(low.get(key, markup.value_min), markup.value_min)
            high[key] = max(high.get(key, markup.value_max), markup.value_max)
    return {key: NodeMarkup(count, low.get(key), high.get(key)) for key, count in negative.items()}


@contextmanager
def gc_paused() -> Iterator[None]:
    """Pause the cyclic collector while a big set is built and priced. Tens of thousands of small objects
    (inputs, units, results) trigger young collections all the time and old ones that walk the WHOLE heap of the
    process; none of these objects is part of a cycle, so the collector finds nothing and costs about a third of
    the computation (measured at 40k publications). It is restored when the block ends (and only if it was on),
    so a long-lived process loses nothing but the pause."""
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def _priceable_units(publication: PublicationInputs) -> list[UnitInputs]:
    """The units of a publication whose cost is usable: only those are priced."""
    units = [publication.item_unit, *(u for u in publication.variation_units if u is not None)]
    return [u for u in units if u.producto_item_id is not None and u.costo is not None and u.costo > 0]


def _priceable_products(publications: Sequence[PublicationInputs]) -> list[int]:
    """Distinct products whose cost is usable: only those are priced, so only their shipping is looked up."""
    return sorted({unit.producto_item_id for pub in publications for unit in _priceable_units(pub)})


def _priceable_mlas(publications: Sequence[PublicationInputs]) -> list[str]:
    """The publications with at least one priceable unit: only their own shipping cost is looked up."""
    return sorted({pub.item_id for pub in publications if _priceable_units(pub)})


def _shipping(pricing_db: Session, publications: Sequence[PublicationInputs]) -> CostosEnvio:
    """The real shipping costs of the priceable publications: each one's own and its products' MAX (one read)."""
    products = _priceable_products(publications)
    if not products:
        return CostosEnvio()
    return resolver_costos_envio_mlas(pricing_db, products, _priceable_mlas(publications))


def price_publication(
    ctx: PricingContext, inputs: PublicationInputs, envio: Mapping[int, float], envio_propio: Optional[float] = None
) -> PublicationMarkup:
    """One publication: its item-level unit and each variation, priced and aggregated. `envio_propio`, the
    publication's own real shipping cost, wins over the product MAX in `envio` for every unit."""
    item_unit = unit_markup(ctx, inputs.item_unit, envio, envio_propio=envio_propio)
    own = [
        unit_markup(ctx, unit, envio, envio_propio=envio_propio) if unit is not None else None
        for unit in inputs.variation_units
    ]
    return aggregate_publication(item_unit, own)


def _with_ads(
    pricing_db: Session, plan: AdsPlan, markups: Mapping[str, PublicationMarkup], page_ids: Optional[Sequence[str]]
) -> Optional[dict[str, ItemMarkup]]:
    """Apply the Ads of the period to every publication; `None` when the provider failed (the caller keeps the
    plain markup). The page path asks for the page's MLAs, the set-wide path for every MLA with cost.

    Only the Ads provider is allowed to fail softly: it is an external source that may not exist yet. The units
    sold are read from our own database (`UnitsSoldProvider`), so a failure there is a real error and propagates,
    like any other query of the request."""
    try:
        amounts = plan.provider.amounts(page_ids, plan.date_from, plan.date_to)
    except Exception:
        logger.warning("ads provider failed; markup returned without Ads", exc_info=True)
        return None
    units = plan.units.units_by_mla(pricing_db, page_ids, plan.date_from, plan.date_to)
    applied: dict[str, ItemMarkup] = {}
    for item_id, plain in markups.items():
        row = ads_row(amounts.get(item_id), units.get(item_id))
        result = apply_ads(plain, row, plan.formula)
        applied[item_id] = ItemMarkup(
            result.markup, AdsView(result.state, result.amount, row.units or 0, result.per_unit)
        )
    return applied


def compute_markups(
    db: Session,
    pricing_db: Session,
    *,
    item_ids: Optional[Sequence[str]] = None,
    f: Optional[PublicationFilter] = None,
    ctx: Optional[PricingContext] = None,
    ads: Optional[AdsPlan] = None,
    tp: Optional[CostosTp] = None,
) -> MarkupResult:
    """Markup of the given publications (page path) or of a filter's whole set (set-wide path), after Ads when
    an `ads` plan is given."""
    started = time.perf_counter()
    with gc_paused():
        inputs = fetch_inputs(db, item_ids=item_ids, f=f, tp=tp)
        publications = list(inputs.values())
    # Not inside the pause: these read the database and build few objects.
    envio = _shipping(pricing_db, publications)
    ctx = ctx or build_pricing_context(pricing_db)
    with gc_paused():
        plain = {
            pub.item_id: price_publication(ctx, pub, envio.por_producto, envio.por_mla.get(pub.item_id))
            for pub in publications
        }
    with_ads = _with_ads(pricing_db, ads, plain, item_ids) if ads is not None else None
    if with_ads is None:
        items = {
            item_id: ItemMarkup(
                markup, None, inputs[item_id].variation_ids, _unit_products(inputs[item_id]), inputs[item_id].tp
            )
            for item_id, markup in plain.items()
        }
    else:
        items = {
            item_id: replace(
                item,
                variation_ids=inputs[item_id].variation_ids,
                unit_products=_unit_products(inputs[item_id]),
                tp=inputs[item_id].tp,
            )
            for item_id, item in with_ads.items()
        }
    unpriced = Counter(m.markup.reason for m in items.values() if m.markup.worst is None)
    stats = MarkupStats(
        computed=len(items) - sum(unpriced.values()),
        null_by_reason=dict(unpriced),
        ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return MarkupResult(items, stats, ads_failed=ads is not None and with_ads is None)


@dataclass(frozen=True)
class DetailMarkup:
    """The markup of one publication as the list computes it plus the breakdown of one of its units.

    `breakdown` explains the unit that sorts the publication: the worst variation (`variation_id`), or the
    item-level unit (`variation_id` None) when it has no variations; None when no unit has a value."""

    item: ItemMarkup
    breakdown: Optional[UnitBreakdown]
    variation_id: Optional[int]


def _worst_unit(
    publication: PublicationInputs, markup: PublicationMarkup
) -> tuple[Optional[UnitInputs], Optional[int]]:
    """The inputs (and variation id) of the unit with the lowest value; the first of equal ones.

    `variation_ids`, `variation_units` and `markup.variations` all come from the same `PublicationInputs` in the same
    call (`markup` is `price_publication` of it), so they pair by position; `strict` makes any drift between them an
    error instead of a unit explained with another's figures."""
    if publication.variation_ids:
        units = [
            (variation_id, own if own is not None else publication.item_unit)
            for variation_id, own in zip(publication.variation_ids, publication.variation_units, strict=True)
        ]
    else:
        units = [(None, publication.item_unit)]
    best: Optional[tuple[float, Optional[int], UnitInputs]] = None
    for (variation_id, unit), priced in zip(units, markup.variations, strict=True):
        if priced.value is not None and (best is None or priced.value < best[0]):
            best = (priced.value, variation_id, unit)
    return (None, None) if best is None else (best[2], best[1])


@dataclass(frozen=True)
class DetailUnit:
    """Everything the detail priced ONE publication with: the pricing context, the publication's markup, the unit its
    breakdown explains (`unit` None when no unit has a value) and the shipping that unit was priced with (the
    products' MAX in `envio`, the publication's own cost in `envio_propio`, which wins). Repricing `unit` at another
    price with these same inputs (`unit_markup`) is the header's markup at that price."""

    ctx: PricingContext
    publication: PublicationInputs
    markup: PublicationMarkup
    unit: Optional[UnitInputs]
    variation_id: Optional[int]
    envio: Mapping[int, float]
    envio_propio: Optional[float]


def detail_unit(
    db: Session,
    pricing_db: Session,
    item_id: str,
    *,
    ctx: Optional[PricingContext] = None,
    tp: Optional[CostosTp] = None,
) -> Optional[DetailUnit]:
    """The inputs of `compute_detail` for `item_id` (four or five statements, one shipping batch and the pricing
    context unless given). `None` when the publication is not in the store."""
    return detail_units(db, pricing_db, [item_id], ctx=ctx, tp=tp).get(item_id)


def detail_units(
    db: Session,
    pricing_db: Session,
    item_ids: Sequence[str],
    *,
    ctx: Optional[PricingContext] = None,
    tp: Optional[CostosTp] = None,
) -> dict[str, DetailUnit]:
    """`detail_unit` for many publications with ONE store read and ONE shipping batch (the list's reads), so a caller
    pricing a page of publications does not resolve them one by one. A publication not in the store is absent."""
    publications = fetch_inputs(db, item_ids=list(item_ids), tp=tp) if item_ids else {}
    if not publications:
        return {}
    envio = _shipping(pricing_db, list(publications.values()))
    ctx = ctx or build_pricing_context(pricing_db)
    units: dict[str, DetailUnit] = {}
    for item_id, publication in publications.items():
        own = envio.por_mla.get(publication.item_id)
        markup = price_publication(ctx, publication, envio.por_producto, own)
        unit, variation_id = _worst_unit(publication, markup)
        units[item_id] = DetailUnit(ctx, publication, markup, unit, variation_id, envio.por_producto, own)
    return units


def compute_detail(
    db: Session,
    pricing_db: Session,
    item_id: str,
    *,
    ctx: Optional[PricingContext] = None,
    tp: Optional[CostosTp] = None,
) -> Optional[DetailMarkup]:
    """Markup and breakdown of ONE publication: the inputs (four or five statements), one shipping batch for its
    priceable products and the pure functions of the list (`price_publication`, `unit_breakdown`). `None` when the
    publication is not in the store. No Ads: the detail explains the plain markup."""
    found = detail_unit(db, pricing_db, item_id, ctx=ctx, tp=tp)
    if found is None:
        return None
    breakdown = (
        unit_breakdown(found.ctx, found.unit, found.envio, envio_propio=found.envio_propio)
        if found.unit is not None
        else None
    )
    item = ItemMarkup(
        found.markup,
        variation_ids=found.publication.variation_ids,
        unit_products=_unit_products(found.publication),  # as the list's, so the row's markup c/ SISO matches
        tp=found.publication.tp,
    )
    return DetailMarkup(item, breakdown, found.variation_id)
