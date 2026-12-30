"""The list of publications (design §3.1, §5.1): one row per MLA, filtered, sorted and paged, plus facets.

Statement count is constant for the size of the page: one COUNT, one page SELECT, and one statement per
page-level extra (variation counts, last event, store labels), however many rows the page holds (spec NFR-3).
Reads run under `SET LOCAL statement_timeout` (PgBouncer in transaction mode: LOCAL only, never session state).

Every ordering ends with `item_id`, so paging never repeats or skips a row (spec SRT-2).

Postgres only (`LATERAL` for the last event of each item, `FILTER` for the facet counters, `SET LOCAL`);
its tests are `@pytest.mark.postgres`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional

from sqlalchemy import (
    ARRAY,
    Numeric,
    Text,
    and_,
    any_,
    case,
    cast,
    exists,
    func,
    literal,
    select,
    text,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import array as pg_array
from sqlalchemy.orm import Session

from app.models.marca_pm import MarcaPM
from app.models.ml_publications import MlItemSellerPromotions
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.publicacion_ml import PublicacionML
from app.models.tipo_cambio import TipoCambio
from app.services.costo_si import columna
from app.services.marcas_visibles import filter_visible_brands
from app.services.ml_daily_metrics.groups import NO_GROUP, pm_pairs
from app.services.ml_publications.links import DIVERGENCE_OTHER_PRODUCT, sku_key
from app.services.ml_publications.listing_kind import NO_TYPE_RANK, OTHER_RANK, listing_kind, listing_rank
from app.services.ml_publications.view.display import round_display
from app.services.ml_publications.view.costo_tp import costo_tp_out
from app.services.ml_publications.view.cost_lines import (
    NO_COST_LINES,
    SisoMarkup,
    cost_lines_by_publication,
    siso_markups,
)
from app.services.ml_publications.view.filters import (
    AXES,
    FULFILLMENT,
    LINK_SKU_DIVERGENT,
    NO_STORE,
    STATUS_GONE,
    FilterError,
    PublicationFilter,
    T,
    build_base_select,
    catalog_conditions,
    decode_key,
    encode_key,
    erp_stock,
    linked_product_conditions,
    link_divergence,
    link_state,
    listing_clauses,
    normalized_text,
    price_amount,
    product_links,
    product_pricing,
    promo_clauses,
    status_value,
    stock_clauses,
    stock_total,
    stock_total_of,
)
from app.services.ml_publications.view.markup import PublicationMarkup
from app.services.ml_publications.view.markup_service import (
    ItemMarkup,
    MarkupQuery,
    MarkupResult,
    MarkupStats,
    compute_markups,
    product_markup,
)
from app.services.ml_publications.view.metrics_sort import (
    METRIC_SORTS,
    metric_figure,
    metric_figures,
    needs_margin,
    publication_board,
    ranked_page,
)
from app.services.product_facets import ComboRow, ProductSelection, facet_values

STATEMENT_TIMEOUT = "8s"
SORT_ACTIVITY = "actividad"
# The "Stock propio" column left the screen (owner, 2026-11-10): an old link's sort by it is dropped with its direction.
RETIRED_SORTS = frozenset({"stock_propio"})
SORT_MARKUP = "markup"  # not a column: the worst variation's markup, computed in Python (see `_list_by_markup`)
# not a column either: the worst variation's markup c/ SISO (`cost_lines.siso_markups`), over the same priced set
SORT_MARKUP_SISO = "markup_siso"
MARKUP_SORTS = frozenset({SORT_MARKUP, SORT_MARKUP_SISO})  # the sorts priced in Python over the whole set


def item_listing_kind() -> Any:
    """The publication's kind (Clásica, 3/6/9/12 cuotas): what the type badge shows and `tipo` sorts by."""
    return listing_kind(T.i.listing_type_id, T.i.tags, T.i.installments_campaign)


@dataclass(frozen=True)
class Summary:
    """What a parent row (a product of the Producto view, a node of the Agrupado tree) shows in the Tipo, Estado and
    Precio columns: its publications counted by kind and by status, and the range of the price the list shows. Read
    over ALL the row's publications under the filters, never over the children loaded so far (100 per page)."""

    kind_counts: dict[str, int]  # `item_listing_kind()` -> publications; a publication with no listing type is left out
    status_counts: dict[str, int]  # `status_value()` -> publications (`gone` for a deleted one, as the list says)
    price_min: Optional[float]  # None when no publication has a price
    price_max: Optional[float]


EMPTY_SUMMARY = Summary({}, {}, None, None)


def summary_columns() -> tuple[Any, Any, Any]:
    """A publication's kind, status token and shown price (`price_amount`, the Precio column and `precio` sort), as
    labeled columns over the base select's joins (`filters.joined`)."""
    return item_listing_kind().label("kind"), status_value().label("status"), price_amount().label("price")


def summaries(db: Session, rows: Any) -> dict[Any, Summary]:
    """One `Summary` per key of `rows`: a subquery with one row per (row key `k`, publication) carrying
    `summary_columns()`. ONE statement, grouped by the plain columns of the subquery (a CASE with bound literals
    cannot be repeated in a GROUP BY: Postgres sees two different expressions)."""
    query = select(
        rows.c.k, rows.c.kind, rows.c.status, func.count(), func.min(rows.c.price), func.max(rows.c.price)
    ).group_by(rows.c.k, rows.c.kind, rows.c.status)
    kinds: dict[Any, dict[str, int]] = {}
    states: dict[Any, dict[str, int]] = {}
    lows: dict[Any, list[float]] = {}
    highs: dict[Any, list[float]] = {}
    for key, kind, status_token, count, low, high in db.execute(query).all():
        if kind is not None:
            by_kind = kinds.setdefault(key, {})
            by_kind[kind] = by_kind.get(kind, 0) + int(count)
        by_status = states.setdefault(key, {})
        by_status[status_token] = by_status.get(status_token, 0) + int(count)
        if low is not None:
            lows.setdefault(key, []).append(float(low))
            highs.setdefault(key, []).append(float(high))
    return {
        key: Summary(
            kinds.get(key, {}),
            states[key],
            min(lows[key]) if key in lows else None,
            max(highs[key]) if key in highs else None,
        )
        for key in states
    }


# sort key -> (expression of the first ordering column, descending by default)
SORT_COLUMNS: dict[str, tuple[Any, bool]] = {
    SORT_ACTIVITY: (lambda: T.i.last_trigger_received_at, True),
    "precio": (price_amount, False),
    "titulo": (lambda: func.lower(T.i.title), False),
    "stock_full": (lambda: T.st.full_quantity, True),
    "stock_total": (stock_total, True),
    "stock_erp": (erp_stock, True),
    "actualizado": (lambda: T.i.ml_last_updated, True),
    # the linked product's, as Productos sorts them; blank is no value, last like a missing product
    "codigo": (lambda: func.nullif(func.upper(T.p.codigo), ""), False),
    "marca": (lambda: func.nullif(normalized_text(T.p.marca), ""), False),
    "costo": (lambda: cost_in_pesos(), False),
    # the linked product's current costo SI in pesos (the list cost without one, Q1), next to the list cost `costo`
    # keeps sorting; a row without a product, or a USD cost without a rate, sorts last
    "costo_si": (lambda: costo_si_in_pesos(), False),
    # Clásica, then 3, 6, 9 and 12 cuotas (owner, 2026-11-02); the page sends its tiebreak as the next key
    "tipo": (lambda: listing_rank(item_listing_kind()), False),
}
# Productos' price headers sort by the stored markup of that list (`productos_listing`), never by the price: the key is
# the price column's (`priceColumns.jsx`), the worst markup first like `markup`
PRICE_MARKUP_SORTS = {
    "lista_clasica": "markup_calculado",
    "lista_rebate": "markup_rebate",
    "lista_oferta": "markup_oferta",
    "lista_web": "markup_web_real",
}


def pricing_markup(column: str) -> Any:
    """The linked product's stored markup `column` (`productos_pricing`, one row per product: no row is multiplied)."""
    pp = product_pricing("pp_sort")
    return select(getattr(pp, column)).where(pp.item_id == T.p.item_id).scalar_subquery()


SORT_COLUMNS.update(
    {key: ((lambda column=column: pricing_markup(column)), False) for key, column in PRICE_MARKUP_SORTS.items()}
)
# the cost and the markups are shown only with `ml_metricas.ver_ganancia`
MARGIN_SORTS = frozenset({"costo", "costo_si", *PRICE_MARKUP_SORTS})
DIRECTIONS = ("asc", "desc")
FACET_AXES = AXES
FACET_MAX_BRANDS = 100
AXIS_TOTAL = "__axis_total__"  # the label of a flag axis' every-row count, never a flag name
DEFAULT_LIMIT = 50
# One request's most rows. "Todos" is never one request: the page asks its rows 500 at a time until the list's total,
# however many (filas-sin-limite S1), so each request stays well within STATEMENT_TIMEOUT.
MAX_LIMIT = 10_000


def cost_in_pesos() -> Any:
    """The linked product's cost in pesos: a USD cost at the latest USD rate (null without one), so USD 50 and
    ARS 60000 compare as money. Productos sorts the raw number, which puts every USD cost first."""
    latest_usd = (
        select(TipoCambio.venta)
        .where(TipoCambio.moneda == "USD")
        .order_by(TipoCambio.fecha.desc(), TipoCambio.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return case((T.p.moneda_costo == "USD", T.p.costo * latest_usd), else_=T.p.costo)


def costo_si_in_pesos() -> Any:
    """The linked product's current costo SI in pesos (`columna.orden_catalogo` on `T.p`, alias "p"): USD and ARS
    costs compare as money, as `cost_in_pesos`; null without a cost or a rate, last. Computed once per product, not
    per row: the list has several rows per product (a per-row cost took ~0.8 s over the catalogue, #2366)."""
    return columna.orden_catalogo("p.item_id")


def unconverted_usd_cost() -> Any:
    """A USD cost `cost_in_pesos` has no rate for, in dollars (null otherwise): with no USD rate on record, the USD
    costs still sort, after the peso costs, by their own amount, and before the rows with no cost at all."""
    return case((and_(T.p.moneda_costo == "USD", cost_in_pesos().is_(None)), T.p.costo), else_=None)


# sort key -> the ordering column that breaks its ties, missing values last like the key's own
SORT_TIES: dict[str, Any] = {"costo": unconverted_usd_cost}


@dataclass(frozen=True)
class Sort:
    """The first key, then the next keys (Productos' multi-column sort), each with its direction: any combination of
    database columns, the markup and the Métricas figures. `item_id` always closes the order."""

    key: str
    descending: bool
    then: tuple[tuple[str, bool], ...] = ()

    @property
    def keys(self) -> tuple[str, ...]:
        return (self.key, *(key for key, _ in self.then))

    @property
    def pairs(self) -> tuple[tuple[str, bool], ...]:
        """Every `(key, descending)`, the first one included, in order."""
        return ((self.key, self.descending), *self.then)

    @property
    def figure_keys(self) -> tuple[str, ...]:
        """The keys that are not database columns (the markup, the Métricas figures), in order."""
        return tuple(key for key in self.keys if key not in SORT_COLUMNS)


@dataclass(frozen=True)
class ItemsPage:
    items: list[dict[str, Any]]
    total: int
    markup_stats: Optional[MarkupStats] = None
    ads_failed: bool = False  # the Ads provider raised while pricing this page: the figures are the plain markup


def _default_descending(key: str) -> bool:
    if key in METRIC_SORTS:
        return True  # Métricas' figures: highest first, as Métricas orders them
    return False if key in MARKUP_SORTS else SORT_COLUMNS[key][1]  # markup (c/ SISO too): the worst first


def csv_values(raw: Optional[str]) -> list[str]:
    """`orden` / `dir` as csv, trimmed; an empty `dir` entry is that key's default direction."""
    return [value.strip() for value in raw.split(",")] if (raw or "").strip() else []


def sort_pairs(orden: Optional[str], direction: Optional[str], default: str) -> list[tuple[str, str]]:
    """`orden` and `dir` as csv paired by position, each direction lower-cased ("" when missing: the key's
    default). A blank key takes its direction with it; no key at all is `default`, with the first direction."""
    raw = csv_values(orden)
    wanted = [value.lower() for value in csv_values(direction)]
    if len(wanted) > max(len(raw), 1):
        raise FilterError("dir", "more directions than sort keys")
    wanted += [""] * (len(raw) - len(wanted))
    pairs = [(key, value) for key, value in zip(raw, wanted) if key]
    return pairs or [(default, wanted[0] if wanted else "")]


def parse_sort(orden: Optional[str], direction: Optional[str]) -> Sort:
    """`orden` and `dir` as csv, one direction per key (a missing one is the key's default): Productos'
    multi-column sort, any combination of the known keys."""
    pairs = [pair for pair in sort_pairs(orden, direction, SORT_ACTIVITY) if pair[0] not in RETIRED_SORTS]
    pairs = pairs or [(SORT_ACTIVITY, "")]
    keys = [key for key, _ in pairs]
    known = [*SORT_COLUMNS, SORT_MARKUP, SORT_MARKUP_SISO, *METRIC_SORTS]
    for key in keys:
        if key not in known:
            raise FilterError("orden", f"unknown value {key!r}; known: {', '.join(known)}")
    if len(set(keys)) < len(keys):
        raise FilterError("orden", "a sort key appears more than once")
    for _, value in pairs:
        if value and value not in DIRECTIONS:
            raise FilterError("dir", f"unknown value {value!r}; known: {', '.join(DIRECTIONS)}")
    descending = [(value == "desc") if value else _default_descending(key) for key, value in pairs]
    return Sort(keys[0], descending[0], tuple(zip(keys[1:], descending[1:])))


def bound(db: Session, timeout: Optional[str] = None) -> None:
    """Bound the rest of the request's transaction in time (released by the commit or rollback that ends it); the
    list's own `STATEMENT_TIMEOUT` unless the caller (the detail) names a tighter one.

    JIT is off for the same transaction: these statements run in tens or hundreds of milliseconds, but their
    correlated product subqueries price them near a million, past `jit_optimize_above_cost`, and the compile
    alone took about 1.1 s of a 1.3 s count with a brand or PM filter (5 to 8 s per screen of facets)."""
    # one round trip, as before: the statement counts the view pins stay what they were
    db.execute(text(f"SET LOCAL statement_timeout = '{timeout or STATEMENT_TIMEOUT}'; SET LOCAL jit = off"))


def pm_pairs_by_user(db: Session, user_ids: Optional[tuple[int, ...]] = None) -> dict[int, tuple[tuple[str, str], ...]]:
    """Each PM's (marca, categoria) pairs, trimmed and upper-cased like the tree keys them, in one query: the pairs
    `resolve_pm_pairs` matches for `pms`. `user_ids` None reads every PM (every user with `marcas_pm` rows); a PM whose
    rows all lack a brand or a category still gets an entry, with no pairs (it then matches nothing)."""
    query = db.query(MarcaPM.usuario_id, normalized_text(MarcaPM.marca), normalized_text(MarcaPM.categoria))
    query = query.filter(MarcaPM.usuario_id.isnot(None) if user_ids is None else MarcaPM.usuario_id.in_(user_ids))
    by_user: dict[int, set[tuple[str, str]]] = {}
    for usuario_id, marca, categoria in query.all():
        pairs = by_user.setdefault(usuario_id, set())
        if marca and categoria:
            pairs.add((marca, categoria))
    return {usuario_id: tuple(sorted(pairs)) for usuario_id, pairs in by_user.items()}


def count_items_by_key(db: Session, filters: Mapping[int, PublicationFilter]) -> dict[int, int]:
    """`count_items` of several filters in ONE statement (a UNION ALL of the very same count, one branch per key), so
    each count equals the listing total of its filter. Each filter's `pms` must already be resolved (`pm_pairs` set,
    e.g. from `pm_pairs_by_user`): resolving here would run one query per filter."""
    if not filters:
        return {}
    for f in filters.values():
        if f.pms and f.pm_pairs is None:
            raise RuntimeError("count_items_by_key needs every filter's `pms` resolved to pairs")
    branches = [
        build_base_select(f, literal(key).label("key"), func.count().label("total")) for key, f in filters.items()
    ]
    query = branches[0] if len(branches) == 1 else union_all(*branches)
    return {int(key): total for key, total in db.execute(query).all()}


def resolve_pm_pairs(db: Session, f: PublicationFilter) -> PublicationFilter:
    """Fill `pm_pairs` from the PMs' (marca, categoria) assignments, trimmed and upper-cased like the tree keys them,
    and `pm_group_pairs`, the pairs of the PM node `pm_group` (every PM's pair for `NO_GROUP`) as the tree gives them.

    Idempotent: a filter whose pairs are already resolved (or that has no `pms` / `pm_group`) comes back as it is,
    with no query, so the router resolves once and `list_items` / `facets` may call it again safely."""
    if f.pms and f.pm_pairs is None:
        pairs = {pair for user_pairs in pm_pairs_by_user(db, f.pms).values() for pair in user_pairs}
        f = replace(f, pm_pairs=tuple(sorted(pairs)))
    if f.pm_group is not None and f.pm_group_pairs is None:
        owners = pm_pairs("pm_group_resolved")
        query = select(owners.c.marca, owners.c.categoria)
        if f.pm_group != NO_GROUP:
            query = query.where(owners.c.usuario_id == int(f.pm_group))
        rows = db.execute(query).all()
        f = replace(f, pm_group_pairs=tuple(sorted((marca, categoria) for marca, categoria in rows)))
    return f


def row_columns(*, cost: bool = False) -> list[Any]:
    i, sp, l, p, st = T.i, T.sp, T.l, T.p, T.st  # noqa: E741
    return [
        i.item_id,
        i.title,
        i.thumbnail,
        i.permalink,
        i.status,
        i.sub_status,
        i.listing_type_id,
        item_listing_kind().label("listing_kind"),
        i.catalog_listing,
        i.catalog_product_id,
        i.logistic_type,
        i.official_store_id,
        i.brand.label("ml_brand"),
        i.family_id,
        i.family_name,
        i.user_product_id,
        i.seller_sku.label("sku_attribute"),
        i.seller_custom_field.label("sku_custom_field"),
        i.available_quantity,
        i.price.label("item_price"),
        i.last_trigger_received_at,
        i.gone_at,
        sp.amount.label("sale_amount"),
        sp.regular_amount,
        sp.promotion_type,
        sp.campaign_id,
        exists(
            select(literal(1)).where(
                MlItemSellerPromotions.item_id == i.item_id,
                MlItemSellerPromotions.hay_mejores_ofertas.is_(True),
            )
        ).label("hay_mejores_ofertas"),
        exists(
            select(literal(1)).where(
                MlItemSellerPromotions.item_id == i.item_id,
                MlItemSellerPromotions.hay_mejores_excluido.is_(True),
            )
        ).label("hay_mejores_excluido"),
        # ERP list for this MLA (map allow-listed here for S4), not ML listing_type_id.
        select(PublicacionML.pricelist_id)
        .where(PublicacionML.mla == i.item_id)
        .scalar_subquery()
        .label("erp_pricelist_id"),
        select(PublicacionML.lista_nombre)
        .where(PublicacionML.mla == i.item_id)
        .scalar_subquery()
        .label("lista_nombre"),
        link_state().label("link_state"),
        l.producto_item_id,
        # the LINK's product: `T.p` also names a publication linked per variation only (`filters.primary_product`),
        # which has no item-level product, so its link shows none, as its `producto_item_id` and state do; the
        # product's cost (and the VAT its sell in lines use) only for who sees the margin: without it, not even selected
        *(
            case((l.producto_item_id.isnot(None), column), else_=None).label(label)
            for column, label in (
                (p.codigo, "codigo"),
                (p.descripcion, "descripcion"),
                (p.marca, "marca"),
                *(((p.costo, "costo"), (p.moneda_costo, "moneda_costo"), (p.iva, "costo_iva")) if cost else ()),
            )
        ),
        link_divergence().label("sku_divergence_kind"),
        l.suggested_producto_item_id,
        T.ps.codigo.label("suggested_codigo"),
        T.ps.descripcion.label("suggested_descripcion"),
        st.full_quantity,
        st.own_quantity,
        st.ml_last_updated.label("stock_as_of"),
        erp_stock().label("erp_quantity"),
    ]


# The `tipo` rank (0..6, `listing_kind.KIND_RANKS`) descending: the known kinds 0..4 turned around, another ML type
# (OTHER_RANK) and no type at all (NO_TYPE_RANK) still last. Postgres arrays are 1-based: rank r reads item r + 1.
DESCENDING_RANKS = [*range(OTHER_RANK - 1, -1, -1), OTHER_RANK, NO_TYPE_RANK]


def _column_order(key: str, descending: bool) -> tuple[Any, ...]:
    """One column key and its tie-break, if any (`SORT_TIES`), missing values last in either direction."""
    expressions = [SORT_COLUMNS[key][0](), *((SORT_TIES[key](),) if key in SORT_TIES else ())]
    ordered = tuple((expression.desc() if descending else expression.asc()).nulls_last() for expression in expressions)
    if key == "tipo" and descending:
        # Another ML type, then no type at all, go last either way: only the known kinds turn around (as the board).
        # Ascending already puts them last; descending looks each rank up in DESCENDING_RANKS, one ascending term
        # that reads the kind once.
        rank = listing_rank(item_listing_kind())
        return (pg_array(DESCENDING_RANKS)[rank + 1].asc(), *ordered[1:])
    return ordered


def _columns_order(keys: Any) -> list[Any]:
    """`_column_order` of each `(key, descending)` of `keys`, in order."""
    return [clause for key, descending in keys for clause in _column_order(key, descending)]


def _order_by(sort: Sort) -> list[Any]:
    """The sort keys, then `item_id`, which makes the order total."""
    return [*_columns_order(sort.pairs), T.i.item_id]


def _by_figures(
    db: Session,
    source: Any,
    figures: Mapping[str, Mapping[str, Any]],
    sort: Sort,
    limit: Optional[int],
    offset: int,
) -> list[str]:
    """The ids of `source` (a one-column select of the set) at `[offset, offset + limit)`, ordered by `sort`'s keys in
    their order, then `item_id`. `figures` holds, per key that is not a database column (the worst markup, a Métricas
    figure), each id's figure computed outside the query. They reach the database as arrays of the same length,
    unnested side by side and joined to `source` from its side, so a column key before or after a figure is the
    database's own column, and an id a figure leaves out keeps its row with no value (last, like a missing figure)."""
    ids = sorted({item_id for values in figures.values() for item_id in values})
    names = {key: f"figure_{index}" for index, key in enumerate(figures)}
    figured = select(
        func.unnest(literal(ids, ARRAY(Text))).label("item_id"),
        *(
            func.unnest(literal([values.get(item_id) for item_id in ids], ARRAY(Numeric))).label(names[key])
            for key, values in figures.items()
        ),
    ).subquery("figured")
    order: list[Any] = []
    for key, descending in sort.pairs:
        if key in figures:
            column = figured.c[names[key]]
            order.append((column.desc() if descending else column.asc()).nulls_last())
        else:
            order.extend(_column_order(key, descending))
    query = (
        source.outerjoin(figured, figured.c.item_id == T.i.item_id)
        .order_by(*order, T.i.item_id)
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(query).scalars())


def _ranked_with_columns(db: Session, source: Any, sort: Sort, limit: Optional[int], offset: int) -> list[str]:
    """Column keys and ONE Métricas figure (Publicaciones ML's default, `tipo,facturado_30d`): the Board's rows join
    `source` in the database and one statement orders and cuts the page -- never every MLA's figure shipped out and
    back as the arrays of `_by_figures`."""
    with publication_board(db, source, sort.keys) as b:
        rows = b.rows()
        order: list[Any] = []
        for key, descending in sort.pairs:
            if key in METRIC_SORTS:
                figure = metric_figure(rows, key)
                order.append((figure.desc() if descending else figure.asc()).nulls_last())
            else:
                order.extend(_column_order(key, descending))
        query = (
            source.outerjoin(rows, rows.c.rk == T.i.item_id).order_by(*order, T.i.item_id).limit(limit).offset(offset)
        )
        return list(db.execute(query).scalars())


def _figured_ids(
    db: Session,
    source: Any,
    sort: Sort,
    limit: Optional[int],
    offset: int,
    priced: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> list[str]:
    """A sort with figure keys over `source`: a Métricas figure alone is the Board's ranking; column keys with one
    Métricas figure join the Board's rows in one statement (`_ranked_with_columns`); any other combination takes
    each figure (`priced`: the markups' worst values by key, priced by the caller; the Métricas ones from one Board
    run) then orders."""
    if len(sort.keys) == 1 and sort.key in METRIC_SORTS:
        return ranked_page(db, source, sort.key, sort.descending, limit, offset)
    if len(sort.figure_keys) == 1 and sort.figure_keys[0] in METRIC_SORTS:
        return _ranked_with_columns(db, source, sort, limit, offset)
    metric_keys = [key for key in sort.figure_keys if key in METRIC_SORTS]
    metrics = metric_figures(db, source, metric_keys) if metric_keys else {}
    figures = {key: (priced or {}).get(key, {}) if key in MARKUP_SORTS else metrics[key] for key in sort.figure_keys}
    return _by_figures(db, source, figures, sort, limit, offset)


def _price(row: Any) -> dict[str, Any]:
    if row.sale_amount is not None:
        amount, source = row.sale_amount, "sale_price"
    elif row.item_price is not None:
        amount, source = row.item_price, "item_price"
    else:
        amount, source = None, None
    return {
        "amount": amount,
        "source": source,
        "regular_amount": row.regular_amount if source == "sale_price" else None,
        "promotion_type": row.promotion_type if source == "sale_price" else None,
        "campaign": row.campaign_id if source == "sale_price" else None,
        "pricelist_id": getattr(row, "erp_pricelist_id", None),
        "lista_nombre": getattr(row, "lista_nombre", None),
    }


def with_active_promo(price: dict[str, Any], activa: Any) -> dict[str, Any]:
    """`price` (`_price`'s block) with the started promo ML applies, when there is one: its offer price, what the buyer
    pays, from the same promo the markup prices (`markup._pick_price`, promo first), so the two never disagree when
    ML's stored sale price is older than the promo's last change. Without one, `price` unchanged."""
    if activa is None:
        return price
    return {
        **price,
        "amount": activa.precio,
        "source": "promo_activa",
        "regular_amount": activa.original_price,
        "promotion_type": activa.promotion_type,
        "campaign": activa.promotion_id,
    }


def _seller_sku(row: Any) -> Optional[str]:
    """The publication's SKU: the automatic link's own key (`links.sku_key`), so the row shows what the rule reads."""
    return sku_key(row.sku_attribute, row.sku_custom_field)[0]


def _sku_divergence(row: Any) -> dict[str, Any] | None:
    """The product the publication's SKU names when it disagrees with the linked one (`links.sku_divergence`):
    none for `sin_coincidencia`, which names no single product (a stored suggested id is then stale and is not
    shown); the whole block is None when the SKU agrees."""
    if row.sku_divergence_kind is None:
        return None
    names_product = row.sku_divergence_kind == DIVERGENCE_OTHER_PRODUCT
    return {
        "kind": row.sku_divergence_kind,
        "producto_item_id": row.suggested_producto_item_id if names_product else None,
        "codigo": row.suggested_codigo if names_product else None,
        "descripcion": row.suggested_descripcion if names_product else None,
    }


def _item(row: Any, variations: dict[str, int], labels: dict[int, str], last_events: Optional[dict[str, Any]]) -> dict:
    item = {
        "item_id": row.item_id,
        "title": row.title,
        "thumbnail": row.thumbnail,
        "permalink": row.permalink,
        "status": row.status,
        "sub_status": list(row.sub_status or []),
        "listing_type_id": row.listing_type_id,
        "listing_kind": row.listing_kind,
        "catalog_listing": row.catalog_listing,
        "catalog_product_id": row.catalog_product_id,
        "logistic_type": row.logistic_type,
        "is_full": row.logistic_type == FULFILLMENT,
        "official_store_id": row.official_store_id,
        "store_label": labels.get(row.official_store_id),
        "ml_brand": row.ml_brand,
        "family_id": row.family_id,
        "family_name": row.family_name,
        "user_product_id": row.user_product_id,
        "seller_sku": _seller_sku(row),
        "variations_count": variations.get(row.item_id, 0),
        "gone": row.gone_at is not None or "deleted" in (row.sub_status or ()),  # filters.deleted(), per row
        "gone_at": row.gone_at,
        "price": _price(row),
        "hay_mejores_ofertas": bool(getattr(row, "hay_mejores_ofertas", False)),
        "hay_mejores_excluido": bool(getattr(row, "hay_mejores_excluido", False)),
        "stock": {
            "available": row.available_quantity,
            "full": row.full_quantity,
            "own": row.own_quantity,
            "as_of": row.stock_as_of,
        },
        "erp_stock": {"quantity": row.erp_quantity},  # the linked product's ERP stock, never merged with ML's
        "stock_total": stock_total_of(row.erp_quantity, row.full_quantity),  # ERP + Full, the only sum shown
        "link": {
            "state": row.link_state,
            "producto_item_id": row.producto_item_id,
            "codigo": row.codigo,
            "descripcion": row.descripcion,
            "marca": row.marca,
        },
        "sku_divergence": _sku_divergence(row),
        "last_activity_at": row.last_trigger_received_at,
    }
    if last_events is not None:
        item["last_event"] = last_events.get(row.item_id)
    return item


def row_of(
    row: Any, *, variations_count: int, store_label: Optional[str], last_event: Optional[dict[str, Any]], events: bool
) -> dict[str, Any]:
    """The row of ONE publication from the columns of `row_columns()`, exactly as the list builds it (the detail's
    `row`); the page extras come already resolved. `last_event` only shows while `events` (the flag) is on."""
    labels = {row.official_store_id: store_label} if store_label is not None else {}
    last_events = {row.item_id: last_event} if events and last_event is not None else ({} if events else None)
    return _item(row, {row.item_id: variations_count}, labels, last_events)


def _variation_counts(db: Session, ids: list[str]) -> dict[str, int]:
    rows = db.execute(
        select(T.v.item_id, func.count()).where(T.v.item_id.in_(ids), T.v.gone_at.is_(None)).group_by(T.v.item_id)
    )
    return {item_id: count for item_id, count in rows}


def _store_labels(db: Session, ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = db.query(MlTiendaOficial.store_id, MlTiendaOficial.nombre).filter(MlTiendaOficial.store_id.in_(ids))
    return {store_id: nombre for store_id, nombre in rows}


def _last_events(db: Session, ids: list[str]) -> dict[str, dict[str, Any]]:
    """The newest event of each item (ties by id), one index probe per item: `DISTINCT ON` over the items' events
    read ALL of them to keep one, and the items that sort first by markup are often the busiest."""
    if not ids:
        return {}
    wanted = (
        func.unnest(literal(list(dict.fromkeys(ids)), ARRAY(Text)))
        .table_valued("item_id")
        .render_derived(name="wanted")
    )
    newest = (
        select(T.e.event_type, T.e.observed_at)
        .where(T.e.item_id == wanted.c.item_id)
        .order_by(T.e.observed_at.desc(), T.e.id.desc())
        .limit(1)
        .lateral("newest")
    )
    rows = db.execute(
        select(wanted.c.item_id, newest.c.event_type, newest.c.observed_at).select_from(wanted.join(newest, true()))
    )
    return {item_id: {"event_type": event_type, "observed_at": at} for item_id, event_type, at in rows}


def _assemble(db: Session, rows: list[Any], events: bool) -> list[dict[str, Any]]:
    """The page's row dicts: the page-level extras (variation counts, store labels, last events) in one statement
    each, however many rows there are."""
    ids = [row.item_id for row in rows]
    variations = _variation_counts(db, ids)
    labels = _store_labels(db, sorted({row.official_store_id for row in rows if row.official_store_id is not None}))
    last_events = _last_events(db, ids) if events else None
    return [_item(row, variations, labels, last_events) for row in rows]


def markup_out(item: ItemMarkup) -> dict[str, Any]:
    """The `markup` block of a row: range, worst variation, any-negative, why it has no value and how many
    variations are unpriced. Display values (2 decimals); sorting and filtering use the exact figures."""
    m = item.markup
    out: dict[str, Any] = {
        "min": round_display(m.value_min),
        "max": round_display(m.value_max),
        "worst": round_display(m.worst),
        "any_negative": m.any_negative,
        "reason": m.reason,
        "partial": m.partial,
    }
    if item.ads is not None:
        out["ads"] = {
            "state": item.ads.state,
            "amount": round_display(item.ads.amount),
            "units": item.ads.units,
            "per_unit": round_display(item.ads.per_unit),
        }
    return out


def siso_out(found: SisoMarkup) -> dict[str, Any]:
    """The `markup_siso` block of a row (`cost_lines.SisoMarkup`): range, worst variation, pending units, applies."""
    m = found.markup
    return {
        "min": round_display(m.value_min),
        "max": round_display(m.value_max),
        "worst": round_display(m.worst),
        "pending": found.pending,
        "applies": found.applies,
    }


def attach_costo_tp(item: dict[str, Any], markup: ItemMarkup) -> None:
    """`costo_tp` on a TP store publication priced over it ("Costos TP" on); absent on any other row."""
    if markup.tp is not None:
        item["costo_tp"] = costo_tp_out(markup.tp)


def _attach_markup(
    items: list[dict[str, Any]],
    computed: Mapping[str, ItemMarkup],
    pricing_db: Session,
    siso: Optional[Mapping[str, SisoMarkup]] = None,
) -> None:
    """Each row's `markup` and `markup_siso` (`siso`: already priced for the whole set by a sort on it; otherwise
    priced here for the page's rows, one batch). `markup_siso` is null on every row when its read failed."""
    if siso is None:
        siso = siso_markups(
            pricing_db, {i["item_id"]: computed[i["item_id"]] for i in items if i["item_id"] in computed}
        )
    for item in items:
        if item["item_id"] in computed:
            item["markup"] = markup_out(computed[item["item_id"]])
            attach_costo_tp(item, computed[item["item_id"]])
            found = None if siso is None else siso.get(item["item_id"])
            item["markup_siso"] = None if found is None else siso_out(found)


def attach_cost(items: list[dict[str, Any]], rows: list[Any], pricing_db: Optional[Session] = None) -> None:
    """Each row's linked product cost, as the panel shows it (only for who sees the margin, as the markup). With
    `pricing_db`, also the PPP and sell in lines under it (`cost_lines`); null on a row without a product, absent
    when they could not be built. Companions follow the publication's official store (`cost_lines_by_publication`),
    so a tactical scoped to store A does not paint store B's row."""
    lines: Optional[dict[str, dict[str, Any]]] = None
    if pricing_db is not None:
        lines = cost_lines_by_publication(pricing_db, rows)
    for item, row in zip(items, rows):
        currency = getattr(row.moneda_costo, "value", row.moneda_costo)
        item["costo"] = None if row.costo is None else {"amount": row.costo, "currency": currency}
        if lines is not None:
            item.update(lines.get(str(row.item_id), NO_COST_LINES) if row.producto_item_id else NO_COST_LINES)


def _worst_first(worst: Mapping[str, Optional[float]], descending: bool) -> list[str]:
    """Item ids by their worst variation's markup (`worst`: id -> value); publications without a value last in
    either direction, and `item_id` closes every tie so paging is stable."""
    priced = sorted(item_id for item_id, value in worst.items() if value is not None)
    priced.sort(key=lambda i: worst[i], reverse=descending)  # stable: ties stay by item_id
    unpriced = sorted(item_id for item_id, value in worst.items() if value is None)
    return priced + unpriced


def _priced_figures(
    sort: Sort, result: MarkupResult, pricing_db: Session
) -> tuple[dict[str, dict[str, Optional[float]]], Optional[dict[str, SisoMarkup]]]:
    """The worst values the sort's markup keys order by, per key, over the whole priced set, and the markup c/ SISO
    when the sort names it (priced once, the page's rows then read it). A failed SISO read leaves every row without
    a value: last, as an unpriced publication."""
    figures: dict[str, dict[str, Optional[float]]] = {}
    siso: Optional[dict[str, SisoMarkup]] = None
    if SORT_MARKUP in sort.keys:
        figures[SORT_MARKUP] = {item_id: m.markup.worst for item_id, m in result.items.items()}
    if SORT_MARKUP_SISO in sort.keys:
        siso = siso_markups(pricing_db, result.items)
        figures[SORT_MARKUP_SISO] = {
            item_id: (None if siso is None or item_id not in siso else siso[item_id].markup.worst)
            for item_id in result.items
        }
    return figures, siso


def markup_accepted(db: Session, f: PublicationFilter, markup: MarkupQuery) -> tuple[MarkupResult, frozenset[str]]:
    """The markup filter, applied after the query: the WHOLE filtered set priced once (design §4.4) and the ids of
    the publications `markup.filter` accepts. The one definition of "what the markup filter keeps": the list
    (`_list_by_markup`) and the bulk actions' product resolver (`products.product_ids`) both call it."""
    result = compute_markups(db, markup.pricing_db, f=f, ads=markup.ads, tp=markup.tp)

    def judged(item: ItemMarkup) -> PublicationMarkup:
        # one product asked (`producto=`, a product row or node): only the publication's units of that product, as
        # the Producto view and the tree's product nodes read them (`product_markup`)
        return product_markup(item, f.producto) if f.producto is not None else item.markup

    accepted = frozenset(
        item_id
        for item_id, item in result.items.items()
        if markup.filter.accepts((own := judged(item)).worst, own.any_negative)
    )
    return result, accepted


def _markup_ids(
    db: Session, f: PublicationFilter, sort: Sort, limit: Optional[int], offset: int, markup: MarkupQuery
) -> tuple[list[str], int, MarkupResult, Optional[dict[str, SisoMarkup]]]:
    """The ids at `[offset, offset + limit)` (to the end when `limit` is None) of the set the markup filter keeps,
    in the requested order, its total, the set-wide markup and, when the sort names it, the set-wide markup c/ SISO. Sorting or filtering by markup needs the markup of the
    WHOLE filtered set (design §4.4): price it once and filter it in Python. The markup order is applied in Python
    too; a column order is applied by the database over the accepted ids only, which also cuts the page."""
    result, kept = markup_accepted(db, f, markup)
    figures, siso = _priced_figures(sort, result, markup.pricing_db)
    if len(sort.keys) == 1 and sort.key in MARKUP_SORTS:
        wanted = [item_id for item_id in _worst_first(figures[sort.key], sort.descending) if item_id in kept]
        end = None if limit is None else offset + limit
        return wanted[offset:end], len(wanted), result, siso
    # The database orders only the publications the markup filter accepted and cuts the page: it used to order
    # the whole filtered set and ship every id back just to keep fifty.
    accepted = [item_id for item_id in result.items if item_id in kept]  # the computed order, as before
    total = len(accepted)
    if offset >= total:
        return [], total, result, siso
    only_accepted = build_base_select(f, T.i.item_id).where(T.i.item_id == any_(literal(accepted, ARRAY(Text))))
    if sort.figure_keys:
        priced = {key: {item_id: values[item_id] for item_id in accepted} for key, values in figures.items()}
        return _figured_ids(db, only_accepted, sort, limit, offset, priced), total, result, siso
    page = db.execute(only_accepted.order_by(*_order_by(sort)).limit(limit).offset(offset)).scalars()
    return list(page), total, result, siso


def _rows_for_ids(db: Session, f: PublicationFilter, ids: list[str], *, cost: bool = False) -> list[Any]:
    """The `row_columns()` of `ids` that still match `f`, in the order of `ids` (one statement)."""
    if not ids:
        return []
    found = db.execute(
        build_base_select(f, *row_columns(cost=cost)).where(T.i.item_id == any_(literal(ids, ARRAY(Text))))
    )
    by_id = {row.item_id: row for row in found}
    return [by_id[i] for i in ids if i in by_id]


def _list_by_markup(
    db: Session,
    f: PublicationFilter,
    sort: Sort,
    limit: int,
    offset: int,
    events: bool,
    markup: MarkupQuery,
    lines_db: Optional[Session] = None,
) -> ItemsPage:
    """The page of a markup sort or filter (`_markup_ids`), then only the page's rows (by id), with the markup
    computed for the whole set. A fixed number of statements."""
    page_ids, total, result, siso = _markup_ids(db, f, sort, limit, offset, markup)
    if not page_ids:
        return ItemsPage([], total, result.stats, result.ads_failed)
    rows = _rows_for_ids(db, f, page_ids, cost=True)
    items = _assemble(db, rows, events)
    _attach_markup(items, result.items, markup.pricing_db, siso)
    attach_cost(items, rows, lines_db)
    return ItemsPage(items, total, result.stats, result.ads_failed)


def _check(f: PublicationFilter, sort: Sort, events: bool, can_see_margin: bool) -> None:
    if f.needs_events and not events:
        raise FilterError("evento", "requires the events flag (events.enabled) to be on")
    for key in sort.keys:
        margin = key in MARGIN_SORTS or (key in METRIC_SORTS and needs_margin(key))
        if margin and not can_see_margin:
            raise FilterError("orden", f"{key} requires the ml_metricas.ver_ganancia permission")


def _by_markup(sort: Sort, markup: Optional[MarkupQuery]) -> bool:
    """Whether the order (or the selection) is the markup's, computed in Python over the whole set."""
    asked = MARKUP_SORTS.intersection(sort.keys)
    if markup is not None and (asked or markup.filter.active):
        return True
    if asked:
        raise FilterError("orden", f"{min(asked)} requires the ml_metricas.ver_ganancia permission")
    return False


def count_items(db: Session, f: PublicationFilter) -> int:
    """The number of publications `f` keeps: the `total` of `list_items` (it counts through here), so a count read
    elsewhere (the PMs' better-offers badge) always equals the total the listing shows for the same filter."""
    return db.execute(build_base_select(resolve_pm_pairs(db, f), func.count())).scalar_one()


def list_items(
    db: Session,
    f: PublicationFilter,
    sort: Sort,
    limit: int,
    offset: int,
    *,
    events: bool,
    markup: Optional[MarkupQuery] = None,
    can_see_margin: bool = False,
    lines_db: Optional[Session] = None,
) -> ItemsPage:
    """One page of publications. `events` is the `events.enabled` flag: the event filter needs it and the last
    event is only read while it is on. `markup` (the caller may see margins) adds each row's markup; sorting by
    it or filtering on it prices the whole filtered set first. A Métricas sort (`METRIC_SORTS`) ranks the whole
    filtered set by the Board's figures; the margin ones need `can_see_margin` (fail closed: it defaults to no).
    `lines_db` (the pricing database) adds, next to each row's cost, the lines under it (`cost_lines`)."""
    _check(f, sort, events, can_see_margin)
    f = resolve_pm_pairs(db, f)
    if _by_markup(sort, markup):
        return _list_by_markup(db, f, sort, limit, offset, events, markup, lines_db)
    total = count_items(db, f)
    if total == 0 or offset >= total:
        return ItemsPage([], total, None if markup is None else MarkupStats(0, {}, 0.0))
    if sort.figure_keys:  # Métricas figures (the markup's went through `_list_by_markup`)
        page_ids = _figured_ids(db, build_base_select(f, T.i.item_id), sort, limit, offset)
        rows = _rows_for_ids(db, f, page_ids, cost=markup is not None)
    else:
        rows = db.execute(
            build_base_select(f, *row_columns(cost=markup is not None))
            .order_by(*_order_by(sort))
            .limit(limit)
            .offset(offset)
        ).all()
    items = _assemble(db, rows, events)
    if markup is None:
        return ItemsPage(items, total)
    result = compute_markups(
        db, markup.pricing_db, item_ids=[row.item_id for row in rows], ads=markup.ads, tp=markup.tp
    )
    _attach_markup(items, result.items, markup.pricing_db)
    attach_cost(items, rows, lines_db)
    return ItemsPage(items, total, result.stats, result.ads_failed)


def ordered_keys(
    db: Session,
    f: PublicationFilter,
    sort: Sort,
    cap: Optional[int],
    *,
    events: bool,
    markup: Optional[MarkupQuery] = None,
    can_see_margin: bool = False,
) -> list[str]:
    """The item ids of the WHOLE filtered set, at most `cap` (every one when None), in the very order `list_items`
    pages them (the markup sort and filter included, through the same `_markup_ids`): the keys an export fixes before
    reading its pages."""
    _check(f, sort, events, can_see_margin)
    f = resolve_pm_pairs(db, f)
    if _by_markup(sort, markup):
        return _markup_ids(db, f, sort, cap, 0, markup)[0]
    if sort.figure_keys:
        return _figured_ids(db, build_base_select(f, T.i.item_id), sort, cap, 0)
    return list(db.execute(build_base_select(f, T.i.item_id).order_by(*_order_by(sort)).limit(cap)).scalars())


def items_for_keys(
    db: Session, f: PublicationFilter, ids: list[str], *, events: bool, markup: Optional[MarkupQuery] = None
) -> ItemsPage:
    """The rows of `ids` in their order, built as `list_items` builds them, each with its markup (priced for these
    ids) when `markup` is given. A key whose row stopped matching `f` is skipped. The markup FILTER is not applied
    again: the keys already passed it."""
    f = resolve_pm_pairs(db, f)
    rows = _rows_for_ids(db, f, list(ids), cost=markup is not None)
    if not rows:
        return ItemsPage([], 0)
    items = _assemble(db, rows, events)
    if markup is None:
        return ItemsPage(items, len(items))
    result = compute_markups(
        db, markup.pricing_db, item_ids=[row.item_id for row in rows], ads=markup.ads, tp=markup.tp
    )
    _attach_markup(items, result.items, markup.pricing_db)
    attach_cost(items, rows)
    return ItemsPage(items, len(items), result.stats, result.ads_failed)


def _grouped(db: Session, f: PublicationFilter, axis: str, key: Any) -> dict:
    """`key -> rows` over the base select without `axis`' own selection, biggest first."""
    count = func.count()
    query = build_base_select(f, key, count.label("n"), skip=axis).group_by(key).order_by(count.desc(), key)
    return {name: count for name, count in db.execute(query)}


def _brand_counts(db: Session, f: PublicationFilter) -> dict:
    """The brand axis: a publication counts under the brand of EACH of its linked products (`product_links`) that
    passes the filter's other conditions about the product (`linked_product_conditions`), once per brand, so a
    brand's count is the `/items` total under `marcas=<brand>`. None (blank) is not offered."""
    pl, pp = product_links("pl_facet"), T.pl_p
    brand = func.nullif(normalized_text(pp.marca), "")  # as the tree keys a brand
    count = func.count(func.distinct(T.i.item_id))
    query = (
        build_base_select(f, brand, count.label("n"), skip="marcas")
        .join(pl, pl.c.item_id == T.i.item_id)
        .outerjoin(pp, pp.item_id == pl.c.producto_item_id)
        .where(
            brand.isnot(None),
            *linked_product_conditions(replace(f, marcas=()), pl.c.producto_item_id, pp, T.i.item_id),
        )
        .group_by(brand)
        .order_by(count.desc(), brand)
        .limit(FACET_MAX_BRANDS)
    )
    return {name: n for name, n in db.execute(query)}


def _flags(db: Session, f: PublicationFilter, axis: Optional[str], clauses: dict) -> tuple[dict[str, int], int]:
    """One count per flag plus the axis' total (every row, flagged or not), in the same statement."""
    counts = [func.count().filter(clause).label(name) for name, clause in clauses.items()]
    row = dict(db.execute(build_base_select(f, *counts, func.count().label(AXIS_TOTAL), skip=axis)).one()._mapping)
    return row, row.pop(AXIS_TOTAL)


def _link_counts(db: Session, f: PublicationFilter) -> dict[str, int]:
    """The link axis: one count per link state, plus `sku_divergente` (a subset of `auto`, counted in the same
    statement) when any row diverges. Like the states, a value with no rows is not offered. Every row has exactly
    one state, so the axis total is the sum of the states (never of `sku_divergente`)."""
    state, count = link_state(), func.count()
    divergent = func.count().filter(link_divergence().isnot(None))
    query = build_base_select(f, state, count.label("n"), divergent.label("d"), skip="link")
    rows = db.execute(query.group_by(state).order_by(count.desc(), state)).all()
    counts = {name: n for name, n, _ in rows}
    divergent_total = sum(d for _, _, d in rows)
    return {**counts, LINK_SKU_DIVERGENT: divergent_total} if divergent_total else counts


def _promo_counts(db: Session, f: PublicationFilter, started: frozenset[str]) -> dict[str, int]:
    """The promo axis without its own selection: the promo filter's MLAs are left out of the scope, the PxQ ones stay."""
    own = replace(f, mla_scope=f.pxq_scope, mla_exclude=None) if f.promo_filter else f
    return _flags(db, own, None, promo_clauses(started))[0]


def promo_facet(db: Session, f: PublicationFilter, promo_mlas: frozenset[str]) -> dict[str, int]:
    """The `promo` axis of `facets` alone (`con_promo` / `sin_promo`: the publications with and without a started
    promotion, `promo_mlas`), over `f` without its own promo selection: the counts `/items?facets=true` gives."""
    return _promo_counts(db, resolve_pm_pairs(db, f), promo_mlas)


def facets(db: Session, f: PublicationFilter, promo_mlas: Optional[frozenset[str]] = None) -> dict[str, dict[str, int]]:
    """Counts per value of each facet axis: one grouped COUNT per axis over the base select, each axis with its
    own selection left out (so choosing a value never makes its siblings read zero). The brand values are keys as
    the tree writes them (`encode_key`): a screen shows the decoded name and sends the key back unchanged.
    `promo_mlas` (the MLAs with a started promotion, read from another database by the caller) adds the `promo`
    axis, with and without one, leaving out its own selection like the others; without it there is no such axis,
    never a made-up zero.

    `totals` is each chip group's "Todos": the rows without that group's own selection (the other filters still
    apply), so choosing a chip never shrinks it; the list's own `total` stays the caller's. It costs no statement:
    the status, store and link values are exclusive (their sum is every row, less the deleted ones for the status
    axis, which counts them for its `gone` chip) and the flag axes count it alongside."""
    f = resolve_pm_pairs(db, f)
    by_status = _grouped(db, f, "status", status_value())
    by_store = _grouped(db, f, "stores", func.coalesce(cast(T.i.official_store_id, Text), NO_STORE))
    by_brand = _brand_counts(db, f)
    by_listing, listing_total = _flags(db, f, "listing", listing_clauses())
    by_stock, stock_total = _flags(db, f, "stock", stock_clauses())
    by_link = _link_counts(db, f)
    link_total = sum(n for state, n in by_link.items() if state != LINK_SKU_DIVERGENT)
    return {
        "status": by_status,
        "stores": by_store,
        "marcas": {encode_key(name): count for name, count in by_brand.items()},
        "listing": by_listing,
        "link": by_link,
        "stock": by_stock,
        "totals": {
            # "Todos" lists the live rows: a deleted one shows only under its own `gone` chip
            "status": sum(n for status, n in by_status.items() if status != STATUS_GONE),
            "stores": sum(by_store.values()),
            "listing": listing_total,
            "link": link_total,
            "stock": stock_total,
        },
        **({"promo": _promo_counts(db, f, promo_mlas)} if promo_mlas is not None else {}),
    }


def _selected_names(keys: tuple[str, ...]) -> tuple[str, ...]:
    """URL brand / category keys as the cascade compares them: decoded, `NO_GROUP` as the blank value."""
    return tuple("" if key == NO_GROUP else decode_key(key) for key in keys)


def product_options(db: Session, f: PublicationFilter, scope: Optional[PublicationFilter] = None) -> dict[str, list]:
    """The Marca and Subcategoría lists of the product filter (`pubml-filtros` S2), like Productos': the values the
    publications under every OTHER active filter have on their linked products, each list ignoring only its own
    selection, a selected value always offered (the shared cascade, `product_facets.facet_values`). Brands come as
    the catalog spells them (the panel encodes a pick with `encode_key`, as it does a catalog brand); subcategories
    as ids, which the screen names from Productos' catalog. Categories and PMs stay the catalog's lists.

    ONE statement: the distinct (marca, categoria, subcategoria_id) of the linked products under `f` with its four
    product selections cleared, plus whether the pair belongs to one of the selected PMs (`pm_pairs`, already
    resolved). It reads only the store's own tables and the linked catalog rows (`T.pl_p`), like the brand counts,
    never the names (`subcategorias_grupos`, `usuarios`), so the cascade runs on bare rows."""
    f = resolve_pm_pairs(db, f)
    open_f = replace(f, marcas=(), categorias=(), subcategorias=(), no_subcategoria=False, pms=(), pm_pairs=None)
    # A caller limited to some (marca, categoria) pairs (the stock audit's PM scope, `scope.pm_pairs` resolved):
    # the lists come only from those pairs' products, whatever the selection.
    if scope is not None:
        open_f = replace(open_f, pms=scope.pms, pm_pairs=scope.pm_pairs)
    pl, pp = product_links("pl_options"), T.pl_p
    pm_owned = catalog_conditions(replace(open_f, pms=f.pms, pm_pairs=f.pm_pairs, pm_group=None), pp)
    query = (
        build_base_select(
            open_f,
            func.nullif(func.trim(pp.marca), ""),
            func.nullif(func.trim(pp.categoria), ""),
            pp.subcategoria_id,
            (pm_owned[0] if pm_owned else literal(False)).label("owned"),
        )
        .join(pl, pl.c.item_id == T.i.item_id)
        .join(pp, pp.item_id == pl.c.producto_item_id)
        .where(*linked_product_conditions(open_f, pl.c.producto_item_id, pp, T.i.item_id))
        .distinct()
    )
    # A pair any selected PM owns carries the first of them: the cascade only asks whether it meets the selection.
    owner = f.pms[0] if f.pms else None
    rows = [
        ComboRow(marca, categoria, subcat, None, None, owner if owned else None, None)
        for marca, categoria, subcat, owned in db.execute(query)
    ]
    selection = ProductSelection(
        marcas=_selected_names(f.marcas),
        categorias=_selected_names(f.categorias),
        subcategorias=(*f.subcategorias, *((None,) if f.no_subcategoria else ())),
        pms=f.pms,
    )
    values = facet_values(rows, selection)
    # Brands without stock and without an admin exception are not offered; a selected one stays (marcas-sin-stock).
    marcas = filter_visible_brands(db, values.marcas, keep=selection.marcas)
    return {"marcas": marcas, "subcategorias": sorted(values.subcategoria_ids)}
