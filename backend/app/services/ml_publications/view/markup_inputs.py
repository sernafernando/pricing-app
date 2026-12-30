"""The markup INPUTS of a set of publications (design §4.3, §4.4): extracted in three statements (four when some
unit has no price of its own), whatever the size.

SQL only extracts; the maths is `markup.unit_markup` (P2). For each publication the statements read:

1. the item: listing type, tags, the price inputs (current sale price and `ml_items.price`) and the installments
   campaign (the typed column the item mapper fills from the `INSTALLMENTS_CAMPAIGN` sale term), used ONLY when no
   campaign tag is present (the tag wins, see `pricelist_resolver`). The `raw` body is never read: detoasting it
   for every item cost ~190 MB of buffer traffic on a set-wide request;
2. its live variations;
3. every `linked` unit (item level and per variation) with the linked product's cost fields. The cost is the
   product's costo SI (sell-in-costo-si S13, L6.2: "es el que van a usar todas las partes de la empresa"), in its own
   currency (L18), or its list cost when it has no costo SI step (Q1), as `costo_si.lote.actuales` resolves it for
   the linked products of the set: one statement, so pricing a set still costs a fixed number of statements;
4. only when some unit has no usable price (neither the sale price nor `ml_items.price`): the Productos list prices
   its fallback reads, for the products of those units. The big statements do not carry them.

The set is either explicit ids (a page) or a `PublicationFilter` (the whole filtered set, for sorting and
filtering by markup). Statements 2 and 3 are scoped by the ids statement 1 returned, bound as ONE JSON text
parameter (unnested by the server), so the filter's joins run once and neither the statement text nor the cost of
binding grows with the set.

This module is the second view module allowed to name the product catalog (see `test_static_guards.py`): it reads
the cost fields of the products a publication is linked to, in one join from the stored links, and never writes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import ARRAY, Float, Integer, Text, and_, case, cast, func, literal, select, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, aliased, join as orm_join
from sqlalchemy.types import NullType

from app.models.ml_publications import (
    MlItem,
    MlItemProductLink,
    MlItemSalePrice,
    MlItemSellerPromotions,
    MlItemVariation,
)
from app.models.producto import ProductoERP, ProductoPricing
from app.services.costo_si import lote
from app.services.ml_publications.pricelist_resolver import CAMPAIGN_TAGS
from app.services.ml_publications.view.filters import (
    LINK_ITEM_LEVEL,
    LINK_LINKED,
    PublicationFilter,
    build_base_select,
    T,
)
from app.services.ml_publications.view.costo_tp import (
    CostosTp,
    CostoTp,
    PublicacionTp,
    leer_costos_tp,
    publicaciones_tp,
)
from app.services.ml_publications.view.markup import REASON_COSTO_TP_NO_LEIDO, REASON_SIN_COSTO_TP, UnitInputs
from app.services.pricing_columns import PRICELIST_TO_CAMPO

FALLBACK_COLUMNS = tuple(PRICELIST_TO_CAMPO.values())
DEFAULT_IVA = 21.0
_NO_PRICES: Mapping[str, Optional[float]] = MappingProxyType({})  # a unit with a price of its own


@dataclass(frozen=True)
class PublicationInputs:
    """Everything needed to price one publication: its item-level unit and one entry per live variation
    (`None` when that variation has no link of its own; the fallback to the item-level unit is `markup`'s).
    `variation_ids` names the variation of each entry of `variation_units`, in the same order. `tp`: set only on a
    publication of the TP store read with "Costos TP" on; its units then carry the Costo TP."""

    item_id: str
    item_unit: UnitInputs
    variation_units: tuple[Optional[UnitInputs], ...]
    variation_ids: tuple[int, ...] = ()
    tp: Optional[PublicacionTp] = None


def _unnested(ids: Sequence[Any]) -> Any:
    return func.jsonb_array_elements_text(cast(literal(json.dumps(list(ids))), JSONB)).column_valued()


def ids_param(ids: Sequence[str]) -> Any:
    """The ids as ONE JSON text parameter, unnested server side. Bound as an array of N text elements the driver
    quotes and the server parses N literals (about 50 ms for 40k ids, per statement); as one JSON text it is about
    7 ms, and the statement text does not change with N either."""
    return select(_unnested(ids))


def _campaign(item: Any) -> Any:
    """The installments campaign of the item's sale terms (`ml_items.installments_campaign`), unless a campaign tag
    is present: the tag wins, so the column is then not extracted."""
    return case(
        (func.coalesce(item.tags, literal([], ARRAY(Text))).overlap(list(CAMPAIGN_TAGS)), None),
        else_=item.installments_campaign,
    )


def _tags(item: Any) -> Any:
    """`tags` as the driver returns them (a list), skipping SQLAlchemy's per-element array processor: it costs
    more than the whole fetch on a 25k-row set and the elements are already plain strings."""
    return type_coerce(item.tags, NullType()).label("tags")


def _floats(value: Any) -> Optional[float]:
    return None if value is None else float(value)


def _product_columns(product: Any) -> list[Any]:
    """The fields of a linked product the rows carry: its VAT, shipping and subcategory. Its cost is NOT here: it is
    read for the linked products only, in one statement (`lote.actuales`; a join to `lote.actual()` evaluates every
    product of the catalog whatever the set, 127 ms for 3000 products and one publication). The Productos list prices
    are not here either: they are the last resort of the price, needed by few units (`_fallback_rows`)."""
    return [product.iva, product.envio, product.subcategoria_id]


def _rows(db: Session, query: Any) -> list[Any]:
    """Run a column query through the connection of the session's transaction. `Session.execute` wraps the rows
    of a statement built from ORM entities in the ORM loading layer, which costs about 3x the whole fetch on a
    25k-row set; these statements select plain columns and need none of it."""
    return db.connection().execute(query).all()


def _item_rows(db: Session, item_ids: Optional[Sequence[str]], f: Optional[PublicationFilter]) -> list[Any]:
    """One row per publication: its price inputs and its ITEM-LEVEL unit (link, product cost fields). A filter is
    the list's own base select (one pass over the set, no second join to `ml_items`); explicit ids are the same
    joins over `ml_items` keyed by the id array. The item-level link is not filtered by `match_status`, like the
    list's: the table's CHECK constraint makes `producto_item_id` non-null exactly when the status is `linked`."""
    if f is not None:
        columns = [
            T.i.item_id,
            T.i.listing_type_id,
            _tags(T.i),
            cast(T.i.price, Float).label("item_price"),
            cast(T.sp.amount, Float).label("sale_price"),
            _campaign(T.i).label("campaign"),
            T.l.producto_item_id,
            *_product_columns(T.p),
        ]
        return _rows(db, build_base_select(f, *columns))
    item, sale, link, product = (
        aliased(MlItem, name="mi"),
        aliased(MlItemSalePrice, name="msp"),
        aliased(MlItemProductLink, name="ml"),
        aliased(ProductoERP, name="mp"),
    )
    joins = orm_join(
        orm_join(
            orm_join(
                item,
                sale,
                and_(sale.item_id == item.item_id, sale.gone_at.is_(None), sale.http_status.between(200, 299)),
                isouter=True,
            ),
            link,
            and_(link.item_id == item.item_id, link.variation_id == LINK_ITEM_LEVEL),
            isouter=True,
        ),
        product,
        product.item_id == link.producto_item_id,
        isouter=True,
    )
    query = (
        select(
            item.item_id,
            item.listing_type_id,
            _tags(item),
            cast(item.price, Float).label("item_price"),
            cast(sale.amount, Float).label("sale_price"),
            _campaign(item).label("campaign"),
            link.producto_item_id,
            *_product_columns(product),
        )
        .select_from(joins)
        .where(item.item_id.in_(ids_param(item_ids or ())))
    )
    return _rows(db, query)


def _variation_rows(db: Session, ids: Sequence[str]) -> list[Any]:
    v = MlItemVariation
    return _rows(
        db,
        select(v.item_id, v.variation_id)
        .where(v.item_id.in_(ids_param(ids)), v.gone_at.is_(None))
        .order_by(v.item_id, v.variation_id),
    )


def _variation_link_rows(db: Session, ids: Sequence[str]) -> list[Any]:
    """The variation-level links (and their products) of the given publications, item level excluded."""
    link, product = MlItemProductLink, ProductoERP
    return _rows(
        db,
        select(link.item_id, link.variation_id, link.producto_item_id, *_product_columns(product))
        .select_from(orm_join(link, product, product.item_id == link.producto_item_id))
        .where(
            link.item_id.in_(ids_param(ids)), link.variation_id != LINK_ITEM_LEVEL, link.match_status == LINK_LINKED
        ),
    )


def _fallback_rows(db: Session, product_ids: Sequence[int]) -> list[Any]:
    """The Productos list prices of the given products (a product with none has no row)."""
    pricing = ProductoPricing
    return _rows(
        db,
        select(pricing.item_id, *(getattr(pricing, column) for column in FALLBACK_COLUMNS)).where(
            pricing.item_id.in_(select(cast(_unnested(product_ids), Integer)))
        ),
    )


def started_promotions_where() -> tuple[Any, ...]:
    """The seller-promotions rows whose active promo counts: ML's answer stored and live, with a started entry. The
    markup's price (`_promo_revenues`) and the detail's shown price (`detail._item_select`) read the same rows."""
    promotions = MlItemSellerPromotions
    return (
        promotions.gone_at.is_(None),
        promotions.http_status.between(200, 299),
        promotions.started_count > 0,
    )


def _promo_revenues(db: Session, ids: Sequence[str]) -> dict[str, float]:
    """The active promo's revenue (`ingreso_promo_activa`) of the given publications that have one, from the store's
    own seller promotions (ML's answer, `ml_item_seller_promotions`); a gone or failed fetch has none. One statement.
    Only the lists with a started promotion (`started_count`, a typed column) are read: about a quarter of the store,
    1.3 KB each (8.5 MB for the whole store, measured 2026-11-18), never the item's own `raw` body."""
    # Imported here: `ml_promotions_pricing` imports this module (its header unit is `fetch_inputs`').
    from app.services.ml_promotions_pricing import ingreso_promo_activa

    promotions = MlItemSellerPromotions
    rows = _rows(
        db,
        select(promotions.item_id, promotions.raw).where(
            promotions.item_id.in_(ids_param(ids)), *started_promotions_where()
        ),
    )
    revenues = {item_id: ingreso_promo_activa(raw) for item_id, raw in rows}
    return {item_id: revenue for item_id, revenue in revenues.items() if revenue is not None}


def product_ivas(db: Session, product_ids: Sequence[int]) -> dict[int, Optional[float]]:
    """The VAT of the given catalog products (one statement; none for no ids)."""
    if not product_ids:
        return {}
    query = select(ProductoERP.item_id, ProductoERP.iva).where(ProductoERP.item_id.in_(list(product_ids)))
    return {item_id: _floats(iva) for item_id, iva in _rows(db, query)}


def currency_of(value: Any) -> Optional[str]:
    return getattr(value, "value", value)


def _has_price(value: Any) -> bool:
    return value is not None and value > 0


def _over_costo_tp(unit: UnitInputs, costos: Optional[Mapping[int, CostoTp]]) -> UnitInputs:
    """The unit with its product's Costo TP in place of the costo SI, or with no cost and the reason."""
    if unit.producto_item_id is None:
        return unit
    if costos is None:
        return replace(unit, costo=None, moneda_costo=None, tipo_cambio=None, reason_sin_costo=REASON_COSTO_TP_NO_LEIDO)
    cost = costos.get(unit.producto_item_id)
    return replace(
        unit,
        costo=None if cost is None else cost.amount,
        moneda_costo=None if cost is None else cost.currency,
        tipo_cambio=None,
        tipo_cambio_costo_tp=None if cost is None else cost.tipo_cambio,
        reason_sin_costo=REASON_SIN_COSTO_TP,
    )


def _with_costos_tp(db: Session, inputs: dict[str, PublicationInputs], tp: CostosTp) -> None:
    """Puts the Costo TP on the units of the TP store's publications, in place; the others are untouched. One statement
    for the stores plus the reader's fixed ones (none without a TP publication)."""
    ids = publicaciones_tp(db, list(inputs), tp)
    if not ids:
        return
    units = [u for i in ids for u in (inputs[i].item_unit, *inputs[i].variation_units) if u is not None]
    costos = leer_costos_tp(db, {u.producto_item_id for u in units if u.producto_item_id is not None})
    for item_id in ids:
        found = inputs[item_id]
        inputs[item_id] = replace(
            found,
            item_unit=_over_costo_tp(found.item_unit, costos),
            variation_units=tuple(None if u is None else _over_costo_tp(u, costos) for u in found.variation_units),
            tp=PublicacionTp.de(
                ((unit or found.item_unit).producto_item_id for unit in found.variation_units or (None,)), costos
            ),
        )


def fetch_inputs(
    db: Session,
    *,
    item_ids: Optional[Sequence[str]] = None,
    f: Optional[PublicationFilter] = None,
    tp: Optional[CostosTp] = None,
) -> dict[str, PublicationInputs]:
    """Inputs of the given publications, or of every publication of a (PM-resolved) filter; ids that do not
    exist are absent. Exactly one of `item_ids` / `f`. Four statements, plus one for the linked products' cost (none
    without a linked product) and one when some unit has no price of its own, whatever the size of the set. `tp`
    ("Costos TP", only a request of the screen): see `_with_costos_tp`."""
    if (item_ids is None) == (f is None):
        raise ValueError("pass exactly one of `item_ids` or `f`")
    if item_ids is not None and not item_ids:
        return {}
    items = _item_rows(db, item_ids, f)
    if not items:
        return {}
    variations: dict[str, list[int]] = {}
    for item_id, variation_id in _variation_rows(db, [row[0] for row in items]):
        variations.setdefault(item_id, []).append(variation_id)
    # Always the third statement (an empty array when no publication has variations): a fixed count.
    links: dict[tuple[str, int], Any] = {(row[0], row[1]): row for row in _variation_link_rows(db, list(variations))}
    # Always the fourth statement: the revenue of the promo ML applies now, priced before the sale price.
    promo_revenues = _promo_revenues(db, [row[0] for row in items])

    # The list prices are read, in one more statement, for the products of the units whose publication has no
    # price of its own (`_pick_price` reads them only then); none needs them, no statement.
    priceless = {row[0] for row in items if not (_has_price(row[4]) or _has_price(row[3]))}
    needing: set[int] = set()
    if priceless:
        needing.update(row[6] for row in items if row[0] in priceless and row[6] is not None)
        needing.update(row[2] for (item_id, _variation), row in links.items() if item_id in priceless)
    fallbacks: dict[int, dict[str, Optional[float]]] = {pid: dict.fromkeys(FALLBACK_COLUMNS) for pid in needing}
    for pid, *prices in _fallback_rows(db, sorted(needing)) if needing else ():
        fallbacks[pid] = {column: _floats(price) for column, price in zip(FALLBACK_COLUMNS, prices)}

    # The linked products' current cost, one statement for the set (S13: costo SI in its own currency, L18; the list
    # cost without a step, Q1; combos as their components): costo SI is the cost of every markup of the view.
    linked = {row[6] for row in items if row[6] is not None} | {row[2] for row in links.values()}
    costos = lote.actuales(db, linked)

    # A product's fields converted once, however many publications link it: `(costo, moneda, iva, envio, subcat)`,
    # and the USD rate the cost reader found (interfaz §7, the fallback of the screen's).
    products: dict[int, tuple[Any, ...]] = {}
    rates: dict[int, Optional[float]] = {}

    def product_of(pid: int, iva: Any, envio: Any, subcategoria_id: Any) -> tuple[Any, ...]:
        cost = costos.get(pid)
        rates[pid] = None if cost is None else _floats(cost.tipo_cambio)
        found = products[pid] = (
            None if cost is None else _floats(cost.costo),
            None if cost is None else cost.moneda,
            DEFAULT_IVA if iva is None else float(iva),
            None if envio is None else float(envio),
            subcategoria_id,
        )
        return found

    def variation_unit(item: UnitInputs, pid: int, iva: Any, envio: Any, subcat: Any) -> UnitInputs:
        """The unit of a variation with a link of its own: the publication's inputs and ITS product."""
        found = products.get(pid) or product_of(pid, iva, envio, subcat)
        return UnitInputs(
            item.item_id,
            item.listing_type_id,
            item.tags,
            item.sale_terms_campaign,
            item.sale_price,
            item.item_price,
            fallbacks.get(pid, _NO_PRICES),
            pid,
            *found,
            promo_revenue=item.promo_revenue,
            tipo_cambio=rates[pid],
        )

    inputs: dict[str, PublicationInputs] = {}
    for (
        item_id,
        listing_type_id,
        tags,
        item_price,
        sale_price,
        campaign,
        pid,
        iva,
        envio,
        subcat,
    ) in items:
        tags = tuple(tags) if tags else ()
        # the statement already casts both prices to double: no per-row conversion
        if pid is None:
            item_unit = UnitInputs(
                item_id,
                listing_type_id,
                tags,
                campaign,
                sale_price,
                item_price,
                promo_revenue=promo_revenues.get(item_id),
            )
        else:
            found = products.get(pid) or product_of(pid, iva, envio, subcat)
            item_unit = UnitInputs(
                item_id,
                listing_type_id,
                tags,
                campaign,
                sale_price,
                item_price,
                fallbacks.get(pid, _NO_PRICES),
                pid,
                *found,
                promo_revenue=promo_revenues.get(item_id),
                tipo_cambio=rates[pid],
            )
        variation_ids = variations.get(item_id)
        if variation_ids is None:
            inputs[item_id] = PublicationInputs(item_id, item_unit, (), ())
            continue
        own: list[Optional[UnitInputs]] = []
        for variation_id in variation_ids:
            link = links.get((item_id, variation_id))
            own.append(None if link is None else variation_unit(item_unit, *link[2:]))
        inputs[item_id] = PublicationInputs(item_id, item_unit, tuple(own), tuple(variation_ids))
    if tp is not None:
        _with_costos_tp(db, inputs, tp)
    return inputs
