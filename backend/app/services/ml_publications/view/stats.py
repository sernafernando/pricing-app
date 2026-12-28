"""Productos' stat cards (`GET /stats-dinamicos`) over the Publicaciones ML filters (S12d4).

Each card counts the linked products a click on it lists: the screen's filter plus the card's own filter, with the
very meaning those filters have (`filters._precio`, `erp_stock`, `_oferta`, `_pricing_flag`, `_markup_sign`), so a
count and the list it opens can never disagree (`test_stats_postgres.py` checks each card against its list).
Products are the linked ones (`products.product_ids`), in the ERP catalog; in the Producto view (`producto_view`), its rows
(`products.list_products`), so the active products without publications count too.

ONE statement, built to scale: the filtered rows collapse to one row per product first (with its ERP stock and
sync date, read through the view's catalog alias `T.p`), and only then meet the product's pricing and offers, each
once. The filters' own clauses are correlated `EXISTS` per publication;
asked eleven times over a whole unfiltered set they cost seconds (`test_view_volume_postgres.py`).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, false, func, select, true, union_all
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from app.models.oferta_ml import OfertaML
from app.services.ml_publications.view.filters import (
    LINK_LINKED,
    PublicationFilter,
    T,
    build_base_select,
    current_offer,
    lists_unpublished,
    product_has_offer,
    product_pricing,
    product_select,
    publication_filter_in,
    unpublished_select,
)
from app.services.ml_publications.view.listing import resolve_pm_pairs
from app.services.ml_publications.view.products import product_pairs

# The markup cards, Productos' stored markup of each pricing: shown only to who may see the margin.
MARKUP_COLUMNS = {
    "markup_negativo_clasica": "markup_calculado",
    "markup_negativo_rebate": "markup_rebate",
    "markup_negativo_oferta": "markup_oferta",
    "markup_negativo_web": "markup_web_real",
}


def _offered_mlas():
    """The MLAs with a current offer that has a seller price (`filters.current_offer`), once each."""
    o = aliased(OfertaML, name="o_stats")
    return select(o.mla).where(*current_offer(o)).group_by(o.mla).subquery("offered")


NEW_DAYS = 7  # Productos' "Nuevos": synced from the ERP in the last 7 days (`filters` `nuevos_ultimos_7_dias`)


def _is_new(fecha_sync: Any) -> ColumnElement:
    return fecha_sync >= func.now() - timedelta(days=NEW_DAYS)


def _linked_members(f: PublicationFilter, offered: Any) -> Any:
    """The filtered publications collapsed to one row per linked product, with its ERP stock and sync date: each
    publication once per linked product that passes `f`, as the Producto view groups them (`products.product_pairs`;
    `T.p` the product's catalog row, NULL for a product gone from the ERP: in no card)."""
    publications = build_base_select(
        f,
        T.i.item_id.label("mla"),
        # the ERP stock only counts through a link in state `linked` (`filters.erp_stock`)
        (T.l.match_status == LINK_LINKED).label("linked"),
    ).subquery("publications")
    pairs = product_pairs(
        f,
        publications,
        publications.c.mla,
        T.p.item_id.label("product"),
        publications.c.linked,
        T.p.stock,
        T.p.fecha_sync,
    ).subquery("pairs")
    return (
        select(
            pairs.c.product,
            func.bool_or(pairs.c.linked).label("linked"),
            # mejor oferta of the publication itself: some matching publication of the product has one
            func.bool_or(offered.c.mla.isnot(None)).label("own_offer"),
            # the product's own ERP figures, one value per product
            func.max(pairs.c.stock).label("stock"),
            func.max(pairs.c.fecha_sync).label("fecha_sync"),
            true().label("published"),
        )
        .outerjoin(offered, offered.c.mla == pairs.c.mla)
        .where(pairs.c.product.isnot(None))
        .group_by(pairs.c.product)
        .subquery("members")
    )


def _sin_mla_members(f: PublicationFilter) -> Any:
    """With Sin MLA on (`con_mla=false`) the rows are the products to publish (`filters.to_publish`),
    shaped as `members`: there is no link to ask, so its stock is the product's (`filters.PRODUCT_STOCK`), and no
    publication of its own holds an offer."""
    return product_select(f, *_own_member()).subquery("members")


def _own_member() -> tuple[Any, ...]:
    """A product without publications (`T.p`) shaped as `members`. `linked` gates the ERP stock of a publication row
    (`con_stock`); this row IS the product, so its stock always counts: true, never "has a linked publication"."""
    return (
        T.p.item_id.label("product"),
        true().label("linked"),
        false().label("own_offer"),
        T.p.stock.label("stock"),
        T.p.fecha_sync.label("fecha_sync"),
        false().label("published"),
    )


def _product_view_members(f: PublicationFilter, offered: Any) -> Any:
    """The Producto view's rows: the linked products and the ones without publications it lists with them."""
    linked = _linked_members(f, offered)
    if not lists_unpublished(f):
        return linked
    return union_all(select(linked), unpublished_select(f, *_own_member())).subquery("listed")


def _sin_mla_counts(db: Session, f: PublicationFilter) -> dict[str, int]:
    """Productos' "Sin MLA" card: the products to publish (`filters.to_publish`), under the product filters of `f`;
    empty when `f` asks something of the publications (`products.sin_mla_count` answers None then)."""
    if publication_filter_in(f) is not None:
        return {}
    rows = product_select(replace(f, sin_mla=True), T.p.stock.label("stock"), T.p.fecha_sync.label("fecha_sync"))
    rows = rows.subquery("sin_mla")
    cards: dict[str, ColumnElement] = {
        "sin_mla": true(),
        "sin_mla_con_stock": rows.c.stock > 0,
        "sin_mla_sin_stock": rows.c.stock <= 0,  # `filters.PRODUCT_STOCK["erp_sin_stock"]`
        "sin_mla_nuevos": _is_new(rows.c.fecha_sync),
    }
    row = db.execute(select(*(func.count().filter(where).label(card) for card, where in cards.items()))).one()
    return {card: int(getattr(row, card)) for card in cards}


def compute(db: Session, f: PublicationFilter, *, markups: bool, producto_view: bool = False) -> dict[str, int]:
    """The count of every card over `f`; the markup cards only with `markups` (`ml_metricas.ver_ganancia`).
    `producto_view`: its cards count its products without publications too (owner, 2026-12-28), and it has the
    Sin MLA card, when no publication filter is on."""
    f = resolve_pm_pairs(db, f)
    offered = _offered_mlas()
    if f.sin_mla:
        members = _sin_mla_members(f)
    else:
        members = _product_view_members(f, offered) if producto_view else _linked_members(f, offered)
    pp = product_pricing("pp_stats")
    query = select().select_from(members).outerjoin(pp, pp.item_id == members.c.product)
    # mejor oferta of the product: one of the publications linked to it has one (`filters.product_has_offer`)
    has_offer = product_has_offer(members.c.product) if f.oferta_per_product else members.c.own_offer.is_(True)

    # an offer is a publication's: the click's filter lists no product without publications
    has_offer = and_(members.c.published.is_(True), has_offer)

    con_stock = and_(members.c.linked.is_(True), members.c.stock > 0)
    con_precio = pp.precio_lista_ml.isnot(None)
    sin_precio = ~con_precio  # no pricing row reads "sin", as `filters._precio`
    nuevos = _is_new(members.c.fecha_sync)
    cards: dict[str, ColumnElement] = {
        "total": true(),
        "con_stock": con_stock,
        "con_precio": con_precio,
        "con_stock_sin_precio": and_(con_stock, sin_precio),
        "nuevos": nuevos,
        "nuevos_sin_precio": and_(nuevos, sin_precio),
        "oferta_sin_rebate": and_(has_offer, func.coalesce(pp.participa_rebate, false()).is_not(True)),
    }
    if markups:
        # Productos' rule: negative is < 0; NULL or no pricing row is not negative (`filters._markup_sign`)
        cards.update({card: getattr(pp, column) < 0 for card, column in MARKUP_COLUMNS.items()})
    columns = [func.count().filter(where).label(card) for card, where in cards.items()]
    row = db.execute(query.add_columns(*columns)).one()
    counts = {card: int(getattr(row, card)) for card in cards}
    return {**counts, **_sin_mla_counts(db, f)} if producto_view else counts
