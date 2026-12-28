"""The Producto view of the Publicaciones screen (`GET /ml-publications/view/products`): one row per LINKED product over
the MLAs the screen's filter selects, its figures the sum of its publications' Métricas ML figures over the last 30
business days.

One source of truth on this screen: the publication -> product link (`ml_item_product_links`, read by
`filters.product_links`: the item-level link, or an item's live variations' links). A row groups the publications linked
to one product (an item whose variations name two products is in both rows, and counted once in `mla_count`); "Sin
producto" groups the ones with no linked product -- the very sets `/items?producto=` and `/items?sin_producto=` list
under the same filters, so a row's `publications_count` is what opening it shows. The product a sale's frozen cost or
the ERP mirror names (what Métricas ML's own product rows group by) plays no part here.

Nothing is computed twice (one metric, one source). The filter becomes the Board's MLA set (`BoardFilter.mla_source`)
and the Board answers its PUBLICATION rows -- the figures `/items` shows for each MLA (`row_metrics`). ONE statement
then sums them per linked product, sorts and pages:

* units, windows, gross and Total Gauss are summed; the markup is the ratio of the summed markup numerator over the
  summed cost (`board.markup_of`, the Board's own aggregate rule), never an average of percentages; the order-group
  all-or-nothing of numerator and cost is already in each publication's components, and a sum keeps it;
* the last sale is the latest, the ageing counts from it (else from the earliest publication start), as the Board
  ages its own product rows; the 90-day series sums the publications' daily lines (`Board.read_series`);
* a linked publication the Board has no row for (never sold, unknown to the ERP mirror) still counts in its product,
  with no figures; a product none of whose publications has a Board row has no figures at all (`without_figures`);
* the figure sorts put the products without a sale in the 30 days last either way, as `/items` does; the product id
  closes every tie, so pages never repeat or skip a row.

The active products no publication carries are rows too (owner, 2026-12-28; `filters.lists_unpublished`), without
figures: in a figure sort they go after the ones with publications, either way. A filter about the publications leaves
them out.

ONE Board per request and a fixed number of statements whatever the page. `scope_pairs=None`: no PM scoping. Nothing
commits and nothing is written. Postgres only (the Board's temp tables); its tests are `@pytest.mark.postgres`.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Iterator, Optional, Sequence

from sqlalchemy import (
    ARRAY,
    Date,
    Integer,
    String,
    and_,
    any_,
    case,
    cast,
    false,
    func,
    literal,
    null,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session

from app.models.ml_publications import MlItemProductLink
from app.services.ml_daily_metrics import board
from app.services.ml_daily_metrics.sales import NO_PRODUCT
from app.services.ml_publications.view import real_so, row_metrics
from app.services.ml_publications.view.caps import MAX_EXPLICIT_PRODUCT_IDS
from app.services.ml_publications.view.filters import (
    FilterError,
    PublicationFilter,
    T,
    all_deleted,
    build_base_select,
    erp_stock,
    has_product,
    joined,
    linked_product_conditions,
    lists_unpublished,
    product_colors_only,
    product_links,
    product_select,
    publication_filter_in,
    unpublished_select,
)
from app.services.ml_publications.view.cost_lines import NO_COST_LINES, cost_lines
from app.services.ml_publications.view.listing import (
    Summary,
    markup_accepted,
    resolve_pm_pairs,
    summaries,
    summary_columns,
)
from app.services.ml_publications.view.markup_service import MarkupQuery, MarkupResult, product_markup

# `orden` -> (the summed row's column, whether it is a margin figure: `ml_metricas.ver_ganancia` only, whether it is a
# Métricas figure: `ml_metricas.ver` only). The figure names are the ones `/items` sorts by.
PRODUCT_SORTS: dict[str, tuple[str, bool, bool]] = {
    "facturado_30d": ("gross", False, True),
    "unidades_7d": ("w7d", False, True),
    "unidades_30d": ("w30d", False, True),
    "markup_30d": ("markup", True, True),
    "total_gauss_30d": ("tg", True, True),
    # Real 30D c/ SO (D1): `real_so.markup_so_sql` over the summed row's sell out, the plain markup where none applies
    # (what the column shows); only on a page read with the Board's sell out (`sell`)
    "markup_sell_30d": ("markup_sell_shown", True, True),
    "titulo": ("name", False, False),
}
SortKeys = Sequence[tuple[str, bool]]  # the sort keys after the first, each with whether it is descending
DEFAULT_SORT = "facturado_30d"
NEUTRAL_SORT = "titulo"  # the default for a caller who may not see Métricas' figures
NO_PRODUCT_LABEL = "Sin producto"

# The Board's publication-row figures a product sums.
SUMMED = ("units", "gross", "tg", "mtg", "costo", "prev_units", "prev_gross", "prev_tg", "prev_mtg", "prev_costo")
# The sell out sums of a page read with them (`board.ConSo` reads them off the product's `board.Row`).
# D1 (sell-in-costo-si): only the sell out of the Board's lines; their sell in is never read (`real_so`)
SELL_SUMMED = ("sell_out", "m_sell_out", "sell_out_lineas")
WINDOW_COLUMNS = {"3d": "w3d", "7d": "w7d", "15d": "w15d", "30d": "w30d"}
# The figures of `_summed`'s row that `_row` and the sorts read: a product without publications has none.
ROW_FIGURES = (
    *SUMMED,
    *WINDOW_COLUMNS.values(),
    "u24",
    "last_day",
    "last_at",
    "start_day",
    "markup",
    "markup_sell_shown",
)


def needs_margin(key: str) -> bool:
    return PRODUCT_SORTS[key][1]


def needs_metrics(key: str) -> bool:
    return PRODUCT_SORTS[key][2]


def parse_sort(orden: str, then: SortKeys = ()) -> str:
    """The first sort key, every key checked (`then`: the keys after it, Productos' multi-column sort)."""
    key = orden.strip()
    for name in (key, *(name for name, _ in then)):
        if name not in PRODUCT_SORTS:
            raise FilterError("orden", f"must be one of {', '.join(PRODUCT_SORTS)}")
    return key


@dataclass(frozen=True)
class ProductsPage:
    rows: list[board.Row]  # `product_item_id` is `NO_PRODUCT` on the "Sin producto" row
    total: int  # the product rows of the whole filtered set
    mla_count: int  # the publications the filter selects
    without_figures: frozenset[str] = field(default_factory=frozenset)  # keys of rows with no Board row at all
    # key -> the product's cost in its own currency (`{amount, currency}`, None without one); only when asked
    costs: dict[str, Optional[dict[str, Any]]] = field(default_factory=dict)
    # key -> the PPP and sell in lines under that cost (`cost_lines.cost_lines`); only when asked
    lines: Optional[dict[str, dict[str, Any]]] = field(default_factory=dict)  # None: they could not be built
    # key -> what the row shows in Tipo, Estado and Precio (`listing.summaries`), over ALL its publications; a row
    # missing here (no publication: "Sin MLA") reads `listing.EMPTY_SUMMARY`
    summaries: dict[str, Summary] = field(default_factory=dict)
    # keys of the rows without publications that had some, all deleted
    all_deleted: frozenset[str] = field(default_factory=frozenset)


def product_pairs(f: PublicationFilter, mlas: Any, *columns: Any) -> Any:
    """`columns` over each MLA of `mlas` once per linked product (`filters.product_links`: its item-level link or its
    live variations' links; `T.p` the product's catalog row), keeping only the products that pass `f`'s conditions
    about the product (`filters.linked_product_conditions`): a publication with variations in several products is in
    the rows of its products that match, never of a sibling that does not. An MLA with no linked product is one row
    with no product. A publication kept by its own color (`publicacion_color`) passes the color on its linked
    product too; the Producto view's rows read no own color (`filters.product_colors_only`)."""
    pl = product_links("pl_members")
    query = (
        select(*(column(pl) if callable(column) else column for column in columns))
        .select_from(mlas)
        .outerjoin(pl, pl.c.item_id == mlas.c.mla)
        .outerjoin(T.p, T.p.item_id == pl.c.producto_item_id)
    )
    conditions = linked_product_conditions(f, pl.c.producto_item_id, T.p, mlas.c.mla)
    if f.q is not None:  # `q` also matches the publication's own fields
        query = query.join(T.i, T.i.item_id == mlas.c.mla)
    if conditions:
        query = query.where(or_(pl.c.producto_item_id.is_(None), and_(*conditions)))
    return query


def _members(f: PublicationFilter, mla_set: Any) -> Any:
    """Each MLA of the set once per linked product that passes `f` (`product_pairs`) -- the LINK's product id, even
    when the product is gone from the catalog (its name then reads "Producto #<id>") -- so the grouping is exactly
    what `/items?producto=` and `sin_producto` filter on. An MLA with no linked product is one `NO_PRODUCT` row."""
    return product_pairs(
        f,
        mla_set,
        mla_set.c.mla,
        # NO_PRODUCT (0) is the Board's own "no product" sentinel; ERP item ids are positive.
        lambda pl: func.coalesce(pl.c.producto_item_id, NO_PRODUCT).label("product"),
        T.p.descripcion,
        T.p.codigo,
        T.p.marca,
        # `erp_stock` over this row's links: a link names a product only when `linked` (the table's CHECK), so
        # naming one is the `linked` test; a publication linked per variation gets its product's stock
        lambda pl: erp_stock(pl.c.producto_item_id.isnot(None)).label("stock"),
    ).subquery("members")


def _summed(members: Any, rows: Any) -> Any:
    """One row per linked product: its publications' Board figures summed, its count, its markup."""
    g = (
        select(
            members.c.product,
            func.max(members.c.descripcion).label("descripcion"),
            func.max(members.c.codigo).label("codigo"),
            func.max(members.c.marca).label("marca"),
            func.max(members.c.stock).label("stock"),
            func.count(members.c.mla).label("pubs"),
            func.count(rows.c.rk).label("board_rows"),
            *(func.sum(rows.c[name]).label(name) for name in (*SUMMED, *WINDOW_COLUMNS.values(), "u24")),
            *(func.sum(rows.c[name]).label(name) for name in SELL_SUMMED if name in rows.c),
            func.max(rows.c.last_day).label("last_day"),
            func.max(rows.c.last_at).label("last_at"),
            func.min(rows.c.start_day).label("start_day"),
        )
        .select_from(members.outerjoin(rows, rows.c.rk == members.c.mla))
        .group_by(members.c.product)
        .subquery("products")
    )
    markup = case((g.c.costo > 0, g.c.mtg * 100 / g.c.costo), else_=None)
    shown = markup  # without the sell in / sell out read, the plain markup (its sort is refused before: margin)
    if "sell_out_lineas" in g.c:  # the markup c/ SO (D1, `real_so`), else the plain one
        shown = func.coalesce(real_so.markup_so_sql(g.c), markup)
    # What the row shows (and its name sort): the description, else the code, else the link's id -- a product gone
    # from the catalog keeps a name of its own; "Sin producto" for the publications with no linked product.
    name = case(
        (g.c.product == NO_PRODUCT, literal(NO_PRODUCT_LABEL)),
        else_=func.coalesce(
            func.nullif(g.c.descripcion, ""),
            func.nullif(g.c.codigo, ""),
            literal("Producto #") + cast(g.c.product, String),
        ),
    )
    return select(
        *g.c, false().label("all_deleted"), markup.label("markup"), shown.label("markup_sell_shown"), name.label("name")
    ).subquery("product_rows")


def _own_columns() -> dict[str, Any]:
    """What the row of a product without publications says of itself, by `_summed`'s column names: its name, code,
    brand and ERP stock. The names missing here are figures, and it has none."""
    name = func.coalesce(
        func.nullif(T.p.descripcion, ""), func.nullif(T.p.codigo, ""), literal("Producto #") + cast(T.p.item_id, String)
    )
    return {
        "product": T.p.item_id,
        "descripcion": T.p.descripcion,
        "codigo": T.p.codigo,
        "marca": T.p.marca,
        "stock": T.p.stock,
        "pubs": literal(0),
        "board_rows": literal(0),
        "all_deleted": all_deleted(),
        "name": name,
    }


def _sin_mla_rows(db: Session, f: PublicationFilter) -> Any:
    """The "Sin MLA" products (`filters.product_select`) shaped as `_summed`'s rows."""
    f = resolve_pm_pairs(db, f)
    own = _own_columns()
    return product_select(
        f,
        *(column.label(key) for key, column in own.items()),
        *(null().label(key) for key in ROW_FIGURES),
    ).subquery("product_rows")


def _with_unpublished(f: PublicationFilter, summed: Any, only: Optional[Sequence[int]] = None) -> Any:
    """`summed`'s rows and, when the view lists them under `f` (`filters.lists_unpublished`), one more per product
    without publications: no figure, no publication. `only`: of those products."""
    if not lists_unpublished(f):
        return summed
    own = _own_columns()
    # the columns of `summed`, in its order: UNION pairs them by position
    unpublished = unpublished_select(f, *(own.get(column.key, null()).label(column.key) for column in summed.c))
    if only is not None:
        unpublished = unpublished.where(T.p.item_id == any_(literal(list(only), ARRAY(Integer))))
    return union_all(select(summed), unpublished).subquery("listed_rows")


def _all_deleted(found: Sequence[Any]) -> frozenset[str]:
    return frozenset(str(r["product"]) for r in found if r["all_deleted"])


def _sin_mla_page(found: Sequence[Any], total: int) -> ProductsPage:
    today = board.today_business()
    return ProductsPage(
        [_row(r, today) for r in found],
        total,
        0,
        without_figures=frozenset(str(r["product"]) for r in found),
        all_deleted=_all_deleted(found),
    )


def applied_sort(f: PublicationFilter, key: str, descending: bool, then: SortKeys = ()) -> tuple[str, bool, SortKeys]:
    """The sort the rows of `f` really come in: a "Sin MLA" product has no publication, so no Métricas figure, and
    the sort is the name alone, in the direction asked for it, A to Z when it was not asked (the response says so,
    never the sort that was asked)."""
    if not f.sin_mla:
        return key, descending, tuple(then)
    by_name = dict(((key, descending), *then)).get(NEUTRAL_SORT, False)
    return NEUTRAL_SORT, by_name, ()


def sin_mla_count(db: Session, f: PublicationFilter) -> Optional[int]:
    """How many "Sin MLA" products the product filters of `f` select (the card of Productos); None when `f` asks
    something of the publications, which a product without any cannot answer."""
    if publication_filter_in(f) is not None:
        return None
    rows = _sin_mla_rows(db, replace(f, sin_mla=True))
    return int(db.execute(select(func.count()).select_from(rows)).scalar_one())


def _by(rows: Any, key: str, descending: bool) -> tuple[Any, ...]:
    column = rows.c[PRODUCT_SORTS[key][0]]
    if key == NEUTRAL_SORT:
        # By the name the row shows, case-insensitively; "Sin producto" is not a name: last either way (among the
        # ties of the keys before it when the name is not the first key).
        name = func.lower(column)
        return (rows.c.product == NO_PRODUCT).asc(), name.desc() if descending else name.asc()
    figure = case((rows.c.units > 0, column), else_=None)  # no sale in the 30 days: no figure, last
    # among the rows without the figure, the products without publications after the ones that have some
    return (figure.desc() if descending else figure.asc()).nulls_last(), (rows.c.pubs == 0).asc()


def _ordered(rows: Any, key: str, descending: bool, then: SortKeys = ()) -> tuple[Any, ...]:
    keys = ((key, descending), *then)
    return (*(clause for name, desc in keys for clause in _by(rows, name, desc)), rows.c.product.asc())


def _row(r: Any, today: date) -> board.Row:
    product = int(r["product"])
    # `board.as_date`, `as_datetime` and `as_aware` read the Board's temp-table values (SQLite text vs Postgres
    # types), so a product row reads them exactly as the Board's own rows do.
    ref_day = board.as_date(r["last_day"]) or board.as_date(r["start_day"])
    return board.Row(
        key=str(product),
        product_item_id=product,
        mla=None,
        title=r["name"],
        sku=r["codigo"],
        marca=r["marca"],
        publications_count=int(r["pubs"]),
        units=int(r["units"] or 0),
        gross=board.cents(r["gross"]),
        tg=board.cents(r["tg"]),
        mtg=board.cents(r["mtg"]),
        costo=board.cents(r["costo"]),
        prev_tg=board.cents(r["prev_tg"]),
        prev_mtg=board.cents(r["prev_mtg"]),
        prev_costo=board.cents(r["prev_costo"]),
        windows={name: int(r[column] or 0) for name, column in WINDOW_COLUMNS.items()},
        units_24h=int(r["u24"] or 0),
        last_sale_at=board.as_aware(board.as_datetime(r["last_at"])),
        ageing_days=(today - ref_day).days if ref_day else None,
        stock=int(r["stock"]) if r["stock"] is not None else None,
        **_sell_of(r),
    )


def _sell_of(r: Any) -> dict[str, Any]:
    """The summed sell in / sell out of a row read with them (`SELL_SUMMED`), as the Board's rows carry them; none
    otherwise (the row then has no markup c/ SO, as a Board row read without them)."""
    if "sell_out_lineas" not in r:
        return {}
    money = {name: board.cents(r[name]) for name in ("sell_out", "m_sell_out")}
    return {**money, "sell_out_lineas": int(r["sell_out_lineas"] or 0)}


def _series(b: board.Board, members: Any, by_key: dict[str, board.Row]) -> None:
    """The page's 90-day series: the publications' daily lines summed per linked product, read by the Board's own
    reader (`read_series`: units summed, each day's markup from that day's summed components)."""
    if not by_key:
        return
    fp, lines = b.filtered_pairs(), b.lines
    key = cast(members.c.product, String)
    series = (
        select(
            key.label("rk"),
            lines.c.day,
            func.sum(lines.c.units).label("units"),
            func.sum(lines.c.mtg).label("tg"),
            func.sum(lines.c.mcosto).label("costo"),
        )
        .select_from(fp)
        .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
        .join(members, members.c.mla == fp.c.mla)
        .where(
            members.c.product.in_([int(k) for k in by_key]),
            lines.c.day.between(literal(b.series_from, Date), literal(b.f.date_to, Date)),
        )
        .group_by(members.c.product, lines.c.day)
    )
    # The Board's own series reader (each day's markup from that day's summed components), so a product's
    # sparklines equal the sum of its publications'.
    b.read_series(by_key, series)


def _summaries(db: Session, members: Any, rows: Sequence[board.Row]) -> dict[str, Summary]:
    """The page's rows' `Summary`: ONE statement over every publication of each row (`members`: the same
    (publication, product) pairs its count reads), whatever page of its publications the screen has loaded."""
    if not rows:
        return {}
    pubs = (
        select(members.c.product.label("k"), *summary_columns())
        .select_from(joined())
        .join(members, members.c.mla == T.i.item_id)
        .where(members.c.product == any_(literal([row.product_item_id for row in rows], ARRAY(Integer))))
        .subquery("summary_pubs")
    )
    return {str(key): summary for key, summary in summaries(db, pubs).items()}


@contextmanager
def _product_rows(
    db: Session, f: PublicationFilter, only: Optional[Sequence[int]] = None, sell: bool = False
) -> Iterator[tuple]:
    """The Board over the MLAs `f` selects and the product rows over it, the ones without publications included
    (`_with_unpublished`): `(board, members, rows)`. `only`
    narrows the MLA set to the publications linked to those products (`NO_PRODUCT`: no link) -- every one of them
    `f` selects, so each product's count and figures are the very ones of the whole set. `sell` reads the sell in /
    sell out too (Real 30D c/ SISO; `ml_metricas.ver_ganancia` callers only)."""
    # mejor oferta is a product's (any of its publications), as in Productos
    f = product_colors_only(replace(resolve_pm_pairs(db, f), oferta_per_product=True))
    first, last = row_metrics.window(board.today_business())
    mla_source = build_base_select(f, T.i.item_id)
    if only is not None:
        linked = [k for k in only if k != NO_PRODUCT]
        wanted = [has_product(linked)] if linked else []
        if NO_PRODUCT in only:
            wanted.append(~has_product())
        mla_source = mla_source.where(or_(false(), *wanted))
    board_filter = board.BoardFilter(
        date_from=first, date_to=last, group_by="publication", mla_source=mla_source, sell_in_out=sell
    )
    with board.Board(db, board_filter, scope_pairs=None) as b:
        members = _members(f, b.mla_set)
        yield b, members, _with_unpublished(f, _summed(members, b.rows()), only)


def _costs(
    db: Session, rows: Sequence[board.Row], pricing_db: Optional[Session] = None
) -> tuple[dict[str, Optional[dict[str, Any]]], Optional[dict[str, dict[str, Any]]]]:
    """Each row's product cost in its own currency, as the publication rows carry it (`listing.attach_cost`): one
    statement over the page's products; "Sin producto" and a product with no cost read None. With `pricing_db`, the
    lines under each cost too (`cost_lines.cost_lines`, null on "Sin producto")."""
    ids = [row.product_item_id for row in rows if row.product_item_id != NO_PRODUCT]
    found = {}
    if ids:
        query = select(T.p.item_id, T.p.costo, T.p.moneda_costo, T.p.iva).where(
            T.p.item_id == any_(literal(ids, ARRAY(Integer)))
        )
        found = {int(r.item_id): r for r in db.execute(query)}
    out: dict[str, Optional[dict[str, Any]]] = {}
    for row in rows:
        r = found.get(row.product_item_id)
        currency = getattr(r.moneda_costo, "value", r.moneda_costo) if r is not None else None
        out[row.key] = None if r is None or r.costo is None else {"amount": float(r.costo), "currency": currency}
    if pricing_db is None:
        return out, {}
    by_id = cost_lines(pricing_db, {i: (r.costo, r.moneda_costo, r.iva) for i, r in found.items()})
    if by_id is None:  # the lines could not be built (logged): the rows keep their cost, without them
        return out, None
    return out, {row.key: by_id.get(row.product_item_id, NO_COST_LINES) for row in rows}


def list_products(
    db: Session,
    f: PublicationFilter,
    orden: str,
    descending: bool,
    limit: int,
    offset: int,
    then: SortKeys = (),
    *,
    cost: bool = False,
    pricing_db: Optional[Session] = None,
    sell: bool = False,
) -> ProductsPage:
    """The linked-product rows of the MLAs `f` selects at `[offset, offset + limit)`, in the order `orden` (then
    `then`) names. With `cost` (only for who sees the margin) each row's product cost too, and with `pricing_db` the
    PPP and sell in lines under it; without `cost`, none of them is even read. `sell` reads the sell in / sell out
    of the Board (each row's markup c/ SO, `real_so`; the Board's sell in is never read, D1)."""
    key = parse_sort(orden, then)
    if f.sin_mla:
        rows = _sin_mla_rows(db, f)
        total = db.execute(select(func.count()).select_from(rows)).scalar_one()
        found = []
        if offset < total:
            ordered = _ordered(rows, *applied_sort(f, key, descending, then))
            page = select(rows).order_by(*ordered).limit(limit).offset(offset)
            found = list(db.execute(page).mappings())
        return _sin_mla_page(found, int(total))
    with _product_rows(db, f, sell=sell) as (b, members, rows):
        # The publications are counted once: one linked to two products is a member of both rows.
        total, mla_count = db.execute(
            select(
                select(func.count()).select_from(rows).scalar_subquery(),
                select(func.count(func.distinct(members.c.mla))).scalar_subquery(),
            )
        ).one()
        found: list[Any] = []
        if offset < total:
            page = select(rows).order_by(*_ordered(rows, key, descending, then)).limit(limit).offset(offset)
            found = list(db.execute(page).mappings())
        out = [_row(r, b.today) for r in found]
        _series(b, members, {row.key: row for row in out})
        summary = _summaries(db, members, out)
    without = frozenset(str(r["product"]) for r in found if not r["board_rows"])
    costs, lines = _costs(db, out, pricing_db) if cost else ({}, {})
    return ProductsPage(out, int(total), int(mla_count), without, costs, lines, summary, _all_deleted(found))


def ordered_product_keys(
    db: Session,
    f: PublicationFilter,
    orden: str,
    descending: bool,
    cap: Optional[int],
    then: SortKeys = (),
    sell: bool = False,
) -> list[int]:
    """The product ids (`NO_PRODUCT` for "Sin producto") of every row of the Producto view, at most `cap` (every
    one when None), in the very order `list_products` pages them: the keys an export fixes before reading its pages."""
    key = parse_sort(orden, then)
    if f.sin_mla:
        rows = _sin_mla_rows(db, f)
        query = select(rows.c.product).order_by(*_ordered(rows, *applied_sort(f, key, descending, then))).limit(cap)
        return [int(product) for product in db.execute(query).scalars()]
    with _product_rows(db, f, sell=sell) as (_, _, rows):
        query = select(rows.c.product).order_by(*_ordered(rows, key, descending, then)).limit(cap)
        return [int(product) for product in db.execute(query).scalars()]


def products_for_keys(db: Session, f: PublicationFilter, keys: Sequence[int], sell: bool = False) -> ProductsPage:
    """The product rows of `keys` in their order, built as `list_products` builds them (no series: the export does
    not draw them). A product with no publication left under `f` is skipped."""
    if not keys:
        return ProductsPage([], 0, 0)
    if f.sin_mla:
        rows = _sin_mla_rows(db, f)
        query = select(rows).where(rows.c.product == any_(literal(list(keys), ARRAY(Integer))))
        by_key = {int(r["product"]): r for r in db.execute(query).mappings()}
        found = [by_key[k] for k in keys if k in by_key]
        return _sin_mla_page(found, len(found))
    with _product_rows(db, f, only=keys, sell=sell) as (b, members, rows):
        by_product = {int(r["product"]): r for r in db.execute(select(rows)).mappings()}
        # the publications of the rows returned, counted once (as `list_products` does): the set also holds sibling
        # products of `keys`' publications, which this page does not show
        shown = [k for k in keys if k in by_product]
        mla_count = db.execute(
            select(func.count(func.distinct(members.c.mla))).where(
                members.c.product == any_(literal(shown, ARRAY(Integer)))
            )
        ).scalar_one()
    found = [by_product[k] for k in keys if k in by_product]
    without = frozenset(str(r["product"]) for r in found if not r["board_rows"])
    rows_out = [_row(r, b.today) for r in found]
    return ProductsPage(rows_out, len(found), int(mla_count), without, all_deleted=_all_deleted(found))


def _product_ids_by_markup(db: Session, members: Any, result: MarkupResult, markup: MarkupQuery) -> ProductIds:
    """`product_ids` under the markup filter: a product is in the set when one of its publications' units OF THAT
    PRODUCT pass it (`product_markup`, what `/items?producto=` judges), so a product is never repriced for a sibling
    variation's margin; a publication with no product, on its whole markup. Python over the pairs: the markup is
    computed in Python already, over the whole set."""
    ids: set[int] = set()
    gone: set[int] = set()
    unlinked: set[str] = set()
    for mla, product, in_catalog in db.execute(select(members)).all():
        item = result.items.get(mla)
        if product is None or product == NO_PRODUCT:
            if item is not None and markup.filter.accepts(item.markup.worst, item.markup.any_negative):
                unlinked.add(mla)
            continue
        own = product_markup(item, int(product)) if item is not None else None
        if own is None or not markup.filter.accepts(own.worst, own.any_negative):
            continue
        (ids if in_catalog is not None else gone).add(int(product))
    if len(ids) > MAX_PRODUCT_IDS:
        raise TooManyProducts(len(ids), MAX_PRODUCT_IDS)
    return ProductIds(sorted(ids), len(unlinked), len(gone))


# The most products one bulk action may name, shared with the bulk endpoints (`caps`). Over it the request is refused,
# never truncated (a bulk write over part of the set is the bug).
MAX_PRODUCT_IDS = MAX_EXPLICIT_PRODUCT_IDS


class TooManyProducts(Exception):
    def __init__(self, count: int, cap: int) -> None:
        super().__init__(f"{count} products over the cap of {cap}")
        self.count = count
        self.cap = cap


@dataclass(frozen=True)
class ProductIds:
    item_ids: list[int]  # the distinct linked products in the ERP catalog, ascending
    sin_producto: int  # the matching publications with no linked product (left out of `item_ids`)
    fuera_de_catalogo: int  # the linked products no longer in the ERP catalog (left out: no bulk write can price them)


def product_ids(db: Session, f: PublicationFilter, markup: Optional[MarkupQuery] = None) -> ProductIds:
    """The linked products of the MLAs `f` selects -- the very grouping `list_products` makes
    (`filters.product_links`), so their count is its product rows with publications. The products without any
    (`lists_unpublished`) are never here: a bulk write over the filter must not price what is not published unasked;
    the operator checks them, or asks "Sin MLA". Unlike `list_products`, mejor oferta is asked the
    way the caller asks it (`oferta_por_producto`): in the publication view a product is in the set when one of ITS
    matching publications is, which is what the operator sees.

    `markup` (its filter active) narrows the MLAs as `/items` does, with the same post-query step
    (`listing.markup_accepted`) over the whole filtered set. A linked product the ERP catalog no longer has is left
    out and counted (`fuera_de_catalogo`): the bulk endpoints cannot price it. Raises `TooManyProducts` over
    `MAX_PRODUCT_IDS`. With `sin_mla`, the "Sin MLA" products: no publication, so nothing left out to count."""
    if f.sin_mla:
        if markup is not None and markup.filter.active:
            active = markup.filter
            param = "markup_neg" if active.negative else "markup_min" if active.minimum is not None else "markup_max"
            raise FilterError(param, "the markup filters do not apply to the products without MLA (con_mla=false)")
        rows = _sin_mla_rows(db, f)
        found = db.execute(
            select(rows.c.product, func.count().over().label("total"))
            .order_by(rows.c.product)
            .limit(MAX_PRODUCT_IDS + 1)
        ).all()
        count = found[0].total if found else 0
        if count > MAX_PRODUCT_IDS:
            raise TooManyProducts(int(count), MAX_PRODUCT_IDS)
        return ProductIds([int(row.product) for row in found], 0, 0)
    f = resolve_pm_pairs(db, f)
    base = build_base_select(f, T.i.item_id.label("mla"))
    markup_on = markup is not None and markup.filter.active
    if markup_on:
        # the whole set priced once; each (publication, product) pair is judged on its own units below
        result, _ = markup_accepted(db, f, markup)
    mlas = base.subquery("mlas")
    members = product_pairs(
        f,
        mlas,
        mlas.c.mla,
        lambda pl: pl.c.producto_item_id.label("product"),
        T.p.item_id.label("in_catalog"),
    ).subquery("m")
    if markup_on:
        return _product_ids_by_markup(db, members, result, markup)
    linked = members.c.product.isnot(None) & (members.c.product != NO_PRODUCT)
    priceable = linked & members.c.in_catalog.isnot(None)
    # The ids and their total come from ONE statement (a window over the distinct ids, evaluated before the LIMIT):
    # the cap checks the very snapshot the list is read from, so a product linked meanwhile never slips a list past
    # it. LIMIT cap+1 keeps an over-cap answer small while the window still reports the true total.
    distinct_ids = select(members.c.product).where(priceable).distinct().subquery("ids")
    found = db.execute(
        select(distinct_ids.c.product, func.count().over().label("total"))
        .order_by(distinct_ids.c.product)
        .limit(MAX_PRODUCT_IDS + 1)
    ).all()
    count = found[0].total if found else 0
    if count > MAX_PRODUCT_IDS:
        raise TooManyProducts(int(count), MAX_PRODUCT_IDS)
    sin_producto, gone = db.execute(
        select(
            func.count(func.distinct(case((linked, None), else_=members.c.mla))),
            func.count(func.distinct(case((linked & members.c.in_catalog.is_(None), members.c.product), else_=None))),
        ).select_from(members)
    ).one()
    return ProductIds([int(row.product) for row in found], int(sin_producto), int(gone))


def mlas_by_product(db: Session, product_ids: Sequence[int]) -> dict[int, list[str]]:
    """Every publication linked to each product (the store's own links, `ml_item_product_links`; a link names a product
    only when linked), whatever the filter shows: what Productos' PxQ quick view counts. Each MLA once per product,
    sorted."""
    if not product_ids:
        return {}
    link = MlItemProductLink.__table__.c
    query = (
        select(link.producto_item_id, link.item_id)
        .where(link.producto_item_id.in_(list(product_ids)))
        .distinct()
        .order_by(link.producto_item_id, link.item_id)
    )
    out: dict[int, list[str]] = {}
    for product_id, mla in db.execute(query):
        out.setdefault(int(product_id), []).append(mla)
    return out
