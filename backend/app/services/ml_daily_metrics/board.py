"""The Métricas ML board (ODD `metricas-ml-tablero` T3/T5): one row per
PRODUCT (or per PUBLICATION), with sales windows, markup now vs before,
90-day daily series for the sparklines, last sale and ageing.

Everything is aggregated, filtered, sorted and PAGED in SQL; Python only
shapes the page it gets back.

WHERE THE NUMBERS COME FROM: the tables we already have, never a derived
summary table (ODD "Sin tabla resumen"). `sales.sale_lines` is the ONE
per-sold-item base (accreditation day, frozen-cost product, cancellation
and money rules -- the Ventas ML ones); every window, markup, series, last
sale and ageing is read from it, so 24h <= 3d <= 7d <= 15d <= 30d holds by
construction.

HOW A REQUEST RUNS (`with Board(db, f) as b:` -- see `__enter__`):

1. `__enter__` opens a SAVEPOINT inside the request's transaction and
   materializes, `ON COMMIT DROP` on Postgres, two TEMPORARY tables, each
   `ANALYZE`d (a fresh temp table has no statistics and the planner would
   nest loops over it):
   - `LINES_TABLE`: the base summed per (product, MLA, business day) over
     the days the request reads (period, comparison period, the 90-day
     series) plus the rolling 24h -- ONE pass, through the group-date index;
   - `PAIRS_TABLE`: per (product, MLA) pair, the period, the comparison
     period, the 3/7/15/30-day windows and the 24h, summed from the lines;
     the last sale EVER (`sales.last_sales`, all history); and the pair's
     publication data (newest `mlp_id` wins) and product data, joined --
     never loaded whole into Python. The universe: every publication the
     ERP mirror knows plus every pair ever sold.
   With `BoardFilter.restar_publicidad`, `ADS_TABLE` (Product Ads per MLA and
   AD day, net of IVA only through `ads_cost_net_of_iva`) is materialized too,
   and each MLA's ads are subtracted from its OWNER pair's Total Gauss and
   markup numerator (never the denominator). OFF emits no extra statement. `restar_todo` (third position) also
   takes Display and Brand Ads off the KPI totals, in the unfiltered view only.
   With the toggle ON, "solo con ventas" keeps a row with `units > 0 OR ads_cost_api > 0` (ML's gross spend, so a
   row whose brand contribution takes the net ads to zero or below stays), and the UNFILTERED view
   (`is_unfiltered`) also gets a "sin producto" pair for each MLA no product owns: its ads have no other row.
   When `BoardFilter.mla_source` is set, a third table, `MLA_SET_TABLE`, is
   materialized FIRST (same savepoint) and both tables above are restricted
   to its MLAs; absent, no statement changes.
2. The ROWS (one per product or MLA, before any row filter) and the pairs
   of the surviving rows are materialized the same way, lazily, ONCE per
   distinct way of reading the pairs: the unfiltered read, plus one per pair
   axis (stores, status, type, product) that has a filter and must be
   cleared for its own chip count. `ANALYZE` names only the few columns
   whose value distribution decides a plan (`LINES_STATS` and friends).
3. Every statement after that reads the small temp tables: the KPI totals
   and their daily series, the chip counts, the page (`ORDER BY` +
   `LIMIT/OFFSET`), and the page's pair details and 90-day series -- ONE
   bulk statement each, never one per row.
4. `__exit__` rolls the savepoint back: every CREATE goes with it.

A bounded number of statements per board request whatever the page size or
the volume (a fixed set; plus 4 per pair axis that has a filter; plus up to 5
when an MLA set, a PM scope or a search bounds the groups read: its lookups and
the touched groups; plus, with `sell_in_out`, the KPIs' one lookup of the monto total campaigns ending in the
period, and at most seven more when some do, `Board.remanente`; and the coupon campaigns' aportes of the period's
lines and, for the KPIs, of its comparison's, `line_aportes`: per period, one lookup of the live
coupon contributions, and its bounded
reads only when some touch it; and, for a period with coupons, the comparison's figures, `Board._coupon_extras`),
pinned with the measured timings by
`tests/services/ml_daily_metrics/test_board_volume_postgres.py`. With
`product_item_id` (a product's publication sub-rows) both tables hold only
that product's groups, reached through the frozen-cost product index: the
cost does not depend on how many other products sold.

WHY ONE TRANSACTION: production reaches Postgres through PgBouncer in
TRANSACTION pooling (`app/core/database.py`), so a server connection is ours
only for one transaction. The temp tables must never outlive it (the next
client on that server connection would inherit them) nor be needed after a
commit (later statements may run on another server connection). Hence the
savepoint that is always rolled back, `ON COMMIT DROP` as a second net, and
`Board` refusing loudly if something commits in the middle.

Markup is ALWAYS `SUM(total_gauss) / SUM(costo) x 100` over the selected
rows/days (the per-group all-or-nothing population, `mtg`/`costo`), never an
average of percentages; no cost means no markup (NULL), never 0. The store
is the publication's CURRENT `mlp_official_store_id` (decision in the ODD
doc): a publication that moved store takes its history with it.
"""

from __future__ import annotations

import logging

import json
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple, Union

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Date,
    Integer,
    Numeric,
    String,
    and_,
    any_,
    case,
    cast,
    column,
    false,
    func,
    literal,
    literal_column,
    not_,
    null,
    or_,
    select,
    table,
    text,
    true,
    tuple_,
    union,
    union_all,
    values,
)
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.expression import ClauseElement, Executable

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_ads import (
    MlAdsBrandDay,
    MlAdsCampaignContribution,
    MlAdsDayLedger,
    MlAdsDisplayCampaignDay,
    MlAdsItemDay,
    item_day_without_campaign,
)
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_order_metrics import MlOrderMetrics
from app.models.ml_orders_ops import MlOpsSyncCursor, MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.models.ml_publications import MlItem
from app.models.producto import ProductoERP
from app.models.sell_out import SellOutCampana, SellOutConsumo
from app.services.costo_si import so
from app.services.ml_ads.iva import ads_cost_net_of_iva
from app.services.ml_ads.owner import ads_owner_select
from app.services.ml_coupon_campaigns.line_aportes import line_aportes
from app.services.ml_coupon_campaigns.report import COUPON_FEE
from app.services.ml_daily_metrics import fuera
from app.services.ml_daily_metrics import groups as grouping
from app.services.ml_daily_metrics.groups import DIMENSIONS, NO_GROUP
from app.services.ml_daily_metrics.sales import (
    BUSINESS_TZ,
    NO_PRODUCT,
    LinePredicate,
    business_date,
    day_bounds,
    frozen_cost_of_item,
    groups_touching,
    last_sales,
    lines_source,
    persisted_last_sales,
    reads_persisted_lines,
)
from app.services.ml_orders_ingestion.mode_resolution import MODO_DESCONOCIDO, MODO_FULL, modo_logistico_expr
from app.services.ml_publication_status_service import ML_PUBLICATION_STATUS_MAP
from app.services.ml_publications.listing_kind import OTHER_RANK, listing_kind, listing_kind_from_type, listing_rank
from app.services.ml_publications.view.filters import SearchFields, SearchTerm, item_skus, normalize_q, search_parts
from app.services.ml_sales_query.filters import NO_STORE, SalesFilter, _resolve_pm_pairs, build_scope
from app.services.marcas_visibles import brand_visibility
from app.services.product_facets import (
    ProductFacetOptions,
    ProductSelection,
    product_combo_rows,
    product_facet_options,
)
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.sell_out.resumen import ARS_FILA, Remanente, remanentes
from app.services.ventas_fuera_pdf.ventas import ENVIOS

# "group" is the "Agrupado" view: the pairs summed by `BoardFilter.dimension`.
GROUP_BY = ("product", "publication", "group")
COMPARE = ("periodo_anterior", "anio_anterior")
PUB_STATUSES = ("active", "paused", "closed", "under_review")
PUB_TYPES = ("clasica", "premium", "catalogo", "full")
ALERTS = ("sin_ventas_30d", "ageing_60d", "margen_cayendo")
# canal=fuera|todo (vpf-metricas-canal-fe C3): also the "Sin producto" rows (a fuera line whose code is not in
# productos_erp, or without code). Never on the ML board.
SIN_PRODUCTO_ALERT = "sin_producto"
ALERTS_FUERA = ALERTS + (SIN_PRODUCTO_ALERT,)
# "Costos TP" only (sin-costo-filtro): the rows with a TP-store sold line in the period that lacks a TP cost -- the
# very lines the KPI's "N sin costo" counts (`tp_incompletos`), so the filtered rows add up to that count.
SIN_COSTO_ALERT = "sin_costo"
CANAL_ROW = ("ml", "fuera", "ambos")
# The row's ERP stock (`productos_erp.stock`, deposit 1 -- the "Stock" every
# other screen shows for an ERP product): > 0, <= 0, or unknown (the product
# is not in `productos_erp`, or its stock is NULL). Unknown is its own bucket,
# never folded into "sin stock": a "what to rebuy" list must not fill up with
# rows we know nothing about (ODD "Período y stock").
STOCK_BUCKETS = ("con_stock", "sin_stock", "sin_dato")
# One MORE Stock option (owner 23/12: "no importa donde este el stock", "ponelo como un filtro más"), not a bucket: the
# products with stock anywhere, ERP or Full, their variants and packs included (`stock_audit.stocked_products`, in
# `BoardFilter.stocked`). The three buckets stay the ERP's.
STOCK_ANYWHERE = "anywhere"
STOCK_CHOICES = STOCK_BUCKETS + (STOCK_ANYWHERE,)
# The row's ageing (days since its last sale, or since its oldest
# publication started if it never sold), in the KPI's three buckets: <= 30,
# 31-60, > 60 days. "over_60" IS the "Ageing > 60d" alert (same SQL). A row
# with no reference day at all (never sold, publication with no start or
# creation date) gets `AGEING_NO_REFERENCE`: no chip selects it, and
# excluding chips never drops it (it is not in any excluded bucket).
AGEING_BUCKETS = ("up_to_30", "from_31_to_60", "over_60")
AGEING_NO_REFERENCE = "sin_referencia"
# The chip axes a facet count can clear: PAIR axes filter (product, MLA)
# pairs before they are summed into rows; ROW axes filter the summed rows.
PRODUCT_AXIS = "product"
# "product" stands for the four product facets at once (marca, categoría,
# subcategoría, PM): the option lists read the pairs with ALL of them cleared and
# cascade among themselves (`app.services.product_facets`).
PAIR_AXES = ("stores", "pub_status", "pub_type", PRODUCT_AXIS)
ROW_AXES = ("alerts", "stock", "ageing")
# Sell out (sell-in-sell-out T11): only with `sell_in_out` on. Costo SI T3 D1 / T5 PR B: the board has no sell in; the
# keys `total_gauss_sell` / `markup_sell` keep their names and are the figures c/ SO (`ConSo`).
SELL_SORTS = ("sell_out", "total_gauss_sell", "markup_sell")
# Coupon campaigns (ml-coupon-campaigns S5b): the total and the markup c/ SO y cupones (`ConCupones`), read with
# the sell out figures (the profit view, `sell_in_out`).
COUPON_SORTS = ("total_gauss_cupones", "markup_cupones")
SORTS = (
    "gross",
    "units",
    "units_24h",
    "units_3d",
    "units_7d",
    "units_15d",
    "units_30d",
    "total_gauss",
    "markup",
    "markup_delta",
    "ads_cost",
    "last_sale",
    "ageing",
    "title",
    "stock",
    # Clásica, then 3, 6, 9 and 12 cuotas (owner, 2026-11-02); the gross settles one kind.
    "listing_kind",
    # Total TP: only with "Costos TP" on (the only column it exists in), always on for `tplink.solo`.
    "total_tp",
    *SELL_SORTS,
    *COUPON_SORTS,
)
# The sorts only canal=fuera has (metricas-fuera-iva): the Venta without VAT. Apart from `SORTS`, which every
# canal takes; the router answers 422 for these on any other canal.
FUERA_SORTS = ("gross_sin_iva",)
# The sorts only a node of the "group" view has, apart from `SORTS`: its operations (packs or lone orders, the
# Operaciones KPI's count), the "Ranking de marcas" "Ventas" (owner: "tiene el total de plata de las ventas no la
# cantidad de ventas"). The router takes them only where nodes are ordered and answers 422 everywhere else.
GROUP_SORTS = ("operations",)
MARGIN_SORTS = ("total_gauss", "markup", "markup_delta", "ads_cost", "total_tp", *SELL_SORTS, *COUPON_SORTS)
SERIES_DAYS = 90
WINDOWS = (("3d", 3), ("7d", 7), ("15d", 15), ("30d", 30))
AGEING_ALERT_DAYS = 60
AGEING_OK_DAYS = 30
# "Margen cayendo": the period's markup is at least this many points below the
# comparison period's (decision recorded in the ODD doc).
FALLING_MARGIN_PP = -1
LISTING_TYPES = {"gold_special": "clasica", "gold_pro": "premium"}

# The request's materialized (product, MLA) aggregate: computed once per
# request, read by every statement after it. Production reaches Postgres
# through PgBouncer in TRANSACTION pooling (`app/core/database.py`): a server
# connection is ours only for one transaction. So the table lives and dies
# INSIDE one transaction -- created `ON COMMIT DROP`, inside a SAVEPOINT that
# `Board.__exit__` always rolls back (a rolled-back CREATE leaves nothing
# behind, success or failure), and a commit in between is refused loudly.
PAIRS_TABLE = "board_pair_agg"
LINES_TABLE = "board_lines"
# The por fuera documents' lines, read once per request (canal=fuera|todo only).
FUERA_TABLE = "board_fuera_docs"
# The optional MLA restriction (`BoardFilter.mla_source`): one column of
# distinct MLAs, materialized in the same savepoint as the two tables above.
MLA_SET_TABLE = "board_mla_set"
# Product Ads per (MLA, ad day) over the period and its comparison period: only built with the toggle ON.
ADS_TABLE = "board_ads_lines"
# The groups that have a sold line any request-wide filter could keep (MLA set,
# PM scope, search text): materialized so the lines and the last sales read a
# set of KNOWN size instead of a sub-select the planner sizes at one row.
TOUCHED_TABLE = "board_touched_groups"
# A selection (MLA set, PM scope, search matches) bounds the read only if it is
# this small: the groups are reached through the item and product indexes, one
# probe per value. A wider one touches most orders anyway.
PUSHDOWN_MAX_IDS = 500
ADS_SOURCE = "product_ads"
# The informational Product Ads metrics beside the cost (`ml_ads_item_days` columns, API basis). The Board
# carries them on the owner pairs (`ads_<name>`) only to sum the KPI block of a filtered view.
ADS_METRICS = (
    "clicks",
    "prints",
    "direct_amount",
    "indirect_amount",
    "direct_units",
    "indirect_units",
    "organic_units",
    "organic_amount",
)
# `ads_contribution`: the brand contributions covering part of `ads_cost_api` (ml-ads-brand-contribution S9);
# `ads_no_campaign`: the part of `ads_cost_api` on item rows with no campaign, which no contribution can cover
# (ml-ads-aportes-robust S8).
ADS_PAIR_COLUMNS = ("ads_cost_api", "ads_contribution", "ads_no_campaign", *(f"ads_{name}" for name in ADS_METRICS))
ADS_COVERED = ("closed", "mismatch")
ACCOUNT_SOURCES = ("display", "brand_ads")
# The columns of the request's temp tables that get `ANALYZE` statistics (see
# `Board._materialize`). Each column costs ~5 ms per 25.000 rows, so only the
# ones whose VALUE DISTRIBUTION decides a plan: the day range of the lines, the
# equality filters on the pairs (store, status, listing type) and the row
# filters on the rows (units, stock bucket, ageing bucket). Join keys (`product`, `mla`, `rk`) are left to the
# planner's defaults, except in `FUERA_MEMBER_STATS`: the row counts, which every ANALYZE updates, are what
# kept it from nesting loops over these tables, and analyzing the keys made
# the whole request slower in the measurements.
LINES_STATS = ("day",)
PAIR_STATS = ("store_id", "status", "listing_type")
ROWS_STATS = ("units", "stock_bucket", "ageing_bucket")
# The pair columns the chip counts, the option lists and the KPI series read
# from the rows' pairs (`Board._member_table`).
MEMBER_COLUMNS = (
    "product",
    "mla",
    "store_id",
    "status",
    "listing_type",
    "is_catalog",
    "is_full",
    "marca",
    "categoria",
    "subcategoria_id",
)
MEMBER_STATS = ("store_id",)
# With a por fuera channel the kept pairs are joined with the documents: without statistics of those keys the planner
# takes `mla = 'fuera'` for ONE row and reads every document again for each product sold (prod 29/12: 9.7 s of the
# 12.4 s of canal=fuera, 0.1 s with them). The ML view has no such join and does not pay for them (0.1 to 0.2 s).
FUERA_MEMBER_STATS = MEMBER_STATS + ("product", "mla")
# The cursors whose completed passes keep the sales fresh (same as Ventas ML's
# sync-status): the windowed sweep and the event-driven activity drain.
FRESHNESS_CURSORS = ("sweep", "ml_activity")

logger = logging.getLogger(__name__)


class CreateTempTableAs(Executable, ClauseElement):
    """`CREATE TEMPORARY TABLE <name> [ON COMMIT DROP] AS <select>`, compiled
    by the dialect (bind parameters included). `ON COMMIT DROP` on Postgres
    only: SQLite has no such clause (and no connection pooler to leak to)."""

    inherit_cache = False

    def __init__(self, name: str, query: Any) -> None:
        self.name = name
        self.query = query


@compiles(CreateTempTableAs)
def _compile_create_temp_table_as(element: CreateTempTableAs, compiler: Any, **kw: Any) -> str:
    on_commit = " ON COMMIT DROP" if compiler.dialect.name == "postgresql" else ""
    return f"CREATE TEMPORARY TABLE {element.name}{on_commit} AS {compiler.process(element.query, **kw)}"


M = MercadoLibreItemPublicado
P = ProductoERP


def now_utc() -> datetime:
    """The board's clock -- one seam so tests can freeze it."""
    return datetime.now(timezone.utc)


def today_business() -> date:
    return now_utc().astimezone(BUSINESS_TZ).date()


@dataclass(frozen=True)
class AuditScope:
    """The Auditoría de stock's own filters on the board (auditoria-kpis-metricas): what "Promo aplicada" and "Ocultar
    sin stock" leave, resolved by the router. It narrows the UNIVERSE of pairs, once, where the PM scope does, so the
    KPIs, their series and every chip count read the same pairs. `None` = that filter is off; an empty set keeps
    nothing, except in `sin_promo`, which leaves out: an empty one keeps everything."""

    # "Ocultar sin stock": the products whose audit row has stock (`stock_audit.stocked_products`), on every pair.
    products: Optional[FrozenSet[int]] = None
    # The publication filters on the fuera pairs, which have no publication of their own: the products the audit
    # lists for them (`stock_audit.filtered_products`).
    fuera_products: Optional[FrozenSet[int]] = None
    # "Promo aplicada" on the ML pairs: the MLAs with a started promotion, kept (con) or left out (sin).
    con_promo: Optional[FrozenSet[str]] = None
    sin_promo: Optional[FrozenSet[str]] = None


@dataclass(frozen=True)
class BoardFilter:
    date_from: date
    date_to: date
    compare: str = "periodo_anterior"
    group_by: str = "product"
    # What the "group" view sums by (one of `DIMENSIONS`); ignored otherwise.
    dimension: str = "marca"
    stores: Tuple[str, ...] = ()
    marcas: Tuple[str, ...] = ()
    categorias: Tuple[str, ...] = ()
    subcategorias: Tuple[int, ...] = ()
    pms: Tuple[int, ...] = ()
    # The search box, with Publicaciones ML's operators (`normalize_q`): text is parsed on construction. A `promo:`
    # term carries the MLAs the router resolved (`mlas`); unresolved it matches nothing, as there.
    q: Optional[Union[str, SearchTerm]] = None
    pub_status: Tuple[str, ...] = ()
    pub_type: Tuple[str, ...] = ()
    # Exclusion mirrors inclusion ("hide these"): a pair is dropped when it
    # matches ANY excluded value. Like their include twins, each facet ignores
    # its own axis' exclusion, so a chip keeps showing what it is hiding.
    pub_status_exclude: Tuple[str, ...] = ()
    pub_type_exclude: Tuple[str, ...] = ()
    alerts: Tuple[str, ...] = ()
    # ROW filters on the row's stock bucket (`STOCK_BUCKETS`), include and
    # exclude like the publication chips.
    stock: Tuple[str, ...] = ()
    stock_exclude: Tuple[str, ...] = ()
    # ROW filters on the row's ageing bucket (`AGEING_BUCKETS`).
    ageing: Tuple[str, ...] = ()
    ageing_exclude: Tuple[str, ...] = ()
    # "Solo con ventas en el período": keep only the ROWS (products, or
    # publications) with a unit sold in the period. A row filter, applied to
    # the aggregated row: its windows, markups and series keep every sale.
    # Off unless asked for, here and in the API (rolling-deploy safety); the
    # page turns it on by default and always sends it.
    solo_con_ventas: bool = False
    sort: str = "gross"
    sort_desc: bool = True
    # Optional restriction to a set of MLAs: a one-column SELECT of MLA ids (a
    # caller's own query, e.g. Publicaciones' filtered set). Materialized as the
    # request's `board_mla_set` temp table, INSIDE the board's savepoint, so it
    # lives and dies with the request. `None` (the default) changes NOTHING; an
    # empty set selects NOTHING (never "everything"). A query, not a value:
    # out of equality and hashing, like the rest of the filter's identity.
    mla_source: Optional[Any] = field(default=None, compare=False, hash=False)
    # "Restar publicidad" (ODD `ml-billing-balance`): subtract the ads cost
    # from Total Gauss and markup. OFF by default and absent from every older
    # caller; the router refuses it without `ml_metricas.ver_ganancia`.
    restar_publicidad: bool = False
    # Third position of the toggle (owner decision): also subtract, from the KPI totals, the spend no publication
    # owns (Display, Brand Ads). Needs `restar_publicidad`; only the unfiltered view can carry it.
    restar_todo: bool = False
    # "Costos TP" (metricas-ml-tplink-mode P4): the operations of the TP store group -- the publication's
    # CURRENT store is one of `tp_store_ids` (the `tplink` clave, resolved by the router) -- take the TP cost:
    # their total and markup are Total TP and Markup TP (the main figures, owner 2026-12-11: the total follows the
    # cost), the markup c/ SO too, and Total TP is also reported on its own. Other stores are untouched.
    # OFF by default; OFF emits the very same SQL as before the field existed.
    costos_tp: bool = False
    tp_store_ids: Tuple[int, ...] = ()
    # Sell out (sell-in-sell-out T11; the field keeps its name): each sold line's sell out (a campaign credit, added
    # to its profit), from what the allocator wrote for it. No sell in (Costo SI T5 PR B). Reported NEXT TO the
    # figures without it, which never change. The router sets it for `ml_metricas.ver_ganancia` only.
    # OFF emits the very same SQL as before the field existed.
    sell_in_out: bool = False
    # Coupon campaigns (ml-coupon-campaigns S5b, `ConCupones`): the campaigns' aportes per sold line, read with
    # `sell_in_out` only. The router sets it for Métricas ML's profit view; Publicaciones ML, which shares the board,
    # never reads them. OFF emits the very same SQL as before the field existed.
    cupones: bool = False
    # The sales read (vpf-metricas-canal S1): "ml" (default: the board as it always was, the very same SQL), "fuera"
    # (the GBP PDF operations, `fuera`) or "todo" (both, each line with its own rule, summed). `costo` is the fuera
    # cost basis (Costo D or Precio Costo); `empresas` / `vendedores` narrow the fuera lines only (S4).
    canal: str = "ml"
    costo: str = "costo_d"
    empresas: Tuple[str, ...] = ()
    vendedores: Tuple[str, ...] = ()
    # metricas-vendedor-scope S2: the stored seller names the user may see on the fuera lines (None: every seller),
    # forced by the router (`visibilidad.alcance_vendedor`), never a request parameter.
    alcance_vendedores: Optional[Tuple[str, ...]] = None
    # The Auditoría de stock's own filters (`AuditScope`), resolved by the router. None (the default) emits the very
    # same SQL as before the field existed.
    audit: Optional[AuditScope] = None
    # What `stock=anywhere` keeps, resolved by the router; also given without that filter, for its chip's count. None
    # (the default) emits the very same SQL as before the field existed.
    stocked: Optional[FrozenSet[int]] = None
    # The "group" view's nodes count their operations whatever the sort: the brand ranking shows every figure at once
    # (owner 28/12). OFF (the default) emits the very same SQL as before the field existed.
    count_operations: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.q, str):
            object.__setattr__(self, "q", normalize_q(self.q))
        if self.canal not in fuera.CANALES:
            raise ValueError(f"canal must be one of {fuera.CANALES}: {self.canal!r}")
        if self.costo not in fuera.COSTOS:
            raise ValueError(f"costo must be one of {fuera.COSTOS}: {self.costo!r}")
        if self.restar_todo and not self.restar_publicidad:
            raise ValueError("restar_todo is the third position of restar_publicidad: it needs the toggle on")
        if self.costos_tp and not self.tp_store_ids:
            raise ValueError("costos_tp needs the TP store ids (fail closed: never every store)")


# Every `BoardFilter` field is classified, so a new one cannot silently change
# what an "unfiltered" view is (only that view may show the ads that belong to
# no product). A FILTER narrows the universe of pairs or rows; NAVIGATION picks
# how the same universe is read (period, grouping, sort, the row predicate
# "solo con ventas" -- owner-confirmed not a filter) or is a mode of the board
# itself. Guarded by `test_every_board_filter_field_is_classified`.
FILTER_FIELDS = frozenset(
    {
        "stores",
        "marcas",
        "categorias",
        "subcategorias",
        "pms",
        "q",
        "pub_status",
        "pub_type",
        "pub_status_exclude",
        "pub_type_exclude",
        "alerts",
        "stock",
        "stock_exclude",
        "ageing",
        "ageing_exclude",
        "mla_source",
        "empresas",
        "vendedores",
        "alcance_vendedores",
        "audit",
    }
)
NAVIGATION_FIELDS = frozenset(
    {
        "date_from",
        "date_to",
        "compare",
        "group_by",
        "dimension",
        "solo_con_ventas",
        "sort",
        "sort_desc",
        "restar_publicidad",
        "restar_todo",
        "costos_tp",
        "tp_store_ids",
        "sell_in_out",
        "cupones",
        "canal",
        "costo",
        "stocked",
        "count_operations",
    }
)


def is_unfiltered(f: BoardFilter, scope_pairs: Optional[Sequence[Tuple[str, str]]]) -> bool:
    """Whether the request reads the WHOLE board: the caller sees every product (no PM scope) and no filter field
    is set. Only that view may show the ads that belong to no product (MA-5). Navigation choices, "solo con
    ventas" included, never make a view filtered."""

    def empty(value: Any) -> bool:
        return value is None or (isinstance(value, (tuple, list, set, frozenset, str)) and not value)

    return scope_pairs is None and all(empty(getattr(f, name)) for name in FILTER_FIELDS)


def mlas_in_stores(store_ids: Sequence[int]) -> Any:
    """The MLAs whose CURRENT publication (newest `mlp_id`, as `Board._pub`) is in one of `store_ids`: the store is
    the publication's, never the snapshot column of the order. A one-column SELECT, usable as `mla_source`."""
    latest = select(func.max(M.mlp_id)).where(M.mlp_publicationID.isnot(None)).group_by(M.mlp_publicationID)
    return select(M.mlp_publicationID).where(M.mlp_id.in_(latest), M.mlp_official_store_id.in_(list(store_ids)))


def mla_set_query(source: Any) -> Any:
    """The distinct, non-null MLAs of `source` (exactly one column), as the
    SELECT that `board_mla_set` is created from."""
    columns = list(source.selected_columns)
    if len(columns) != 1:
        raise ValueError(f"mla_source must select exactly one column, got {len(columns)}")
    sub = source.subquery("mla_source")
    only = list(sub.c)[0]
    return select(only.label("mla")).where(only.isnot(None)).distinct()


def previous_period(f: BoardFilter) -> Tuple[date, date]:
    if f.compare == "anio_anterior":
        return _minus_year(f.date_from), _minus_year(f.date_to)
    length = (f.date_to - f.date_from).days + 1
    prev_to = f.date_from - timedelta(days=1)
    return prev_to - timedelta(days=length - 1), prev_to


def _minus_year(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 Feb -> 28 Feb
        return day.replace(year=day.year - 1, day=28)


def markup_of(tg: Optional[Decimal], costo: Optional[Decimal]) -> Optional[Decimal]:
    if not costo or tg is None:
        return None
    return Decimal(tg) / Decimal(costo) * Decimal("100")


def as_date(value: Any) -> Optional[date]:
    """SQLite hands dates back as text; Postgres as `date`."""
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(str(value)[:10])


def as_datetime(value: Any) -> Optional[datetime]:
    """SQLite hands a timestamp read through an untyped temp-table column
    back as text; Postgres as `datetime`."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def as_aware(moment: Optional[datetime]) -> Optional[datetime]:
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


# ── Result shapes ────────────────────────────────────────────────


@dataclass
class Pub:
    mla: str
    store_id: Optional[int] = None
    status: Optional[str] = None
    listing_type: Optional[str] = None
    # Clásica / 3, 6, 9, 12 cuotas (`listing_kind`): what the type badge shows.
    listing_kind: Optional[str] = None
    is_catalog: bool = False
    is_full: bool = False
    title: Optional[str] = None
    thumbnail: Optional[str] = None


class ConSo:
    """The figures "c/ SO" of a `Row` or `Kpis` that Métricas ML shows (Costo SI T3 D1).

    D1 (owner L12): "el costo siso no existe, es costo SI y SO va en la venta, como ganancia adicional, si de ganancia
    tenés 1000 y le agregás 10% tenés 1100 de ganancia". The sale's frozen cost (`costo`) is costo SI, so the sell in
    is never taken off it: total c/ SO = Total Gauss + sell out; markup c/ SO = `so.markup_con_so(limpio, m_sell_out,
    costo)`, `limpio` = the markup population's profit plus its cost (`mtg + costo`), the one rule every area shares.
    The sorts `total_gauss_sell` / `markup_sell` mirror these in SQL (`Board._sell_sort_columns`).

    They apply where some sold line has a sell out (or, the KPIs, a monto total remainder): otherwise None, an empty
    cell (owner: "en las filas que no aplica estaría bueno que directamente esté vacío así no hace ruido"). `sell_out`
    sums the KNOWN sell out only: `sell_out_pendientes` lines have a USD sell out without its rate yet (never read as
    0) and `sell_out_estimados` lines one whose campaign rate is still an estimate. `m_sell_out` keeps only the lines
    inside the markup population; with "Costos TP" ON a TP operation's population is its TP one (TP cost known).

    No sell in (Costo SI T5 PR B, owner L24: "no podemos descontarselo dos veces"): costo SI already holds it."""

    @staticmethod
    def remanente(r: Any) -> Optional[Decimal]:
        """The part of a `Kpis` sell out no sale row carries (`Kpis.sell_out_remanente`); always None for a `Row`,
        which has no such field (rows never carry it, and their shape is pinned)."""
        return getattr(r, "sell_out_remanente", None)

    @staticmethod
    def applies(r: Any) -> bool:
        return bool(r.sell_out_lineas or ConSo.remanente(r) is not None)

    @staticmethod
    def total_gauss(r: Any) -> Optional[Decimal]:
        return None if r.sell_out is None or not ConSo.applies(r) else r.tg + r.sell_out

    @staticmethod
    def markup(r: Any) -> Optional[Decimal]:
        if not ConSo.applies(r):
            return None
        ratio = so.markup_con_so(r.mtg + r.costo, r.m_sell_out, r.costo)
        return None if ratio is None else ratio * Decimal("100")


class ConCupones:
    """The figures "c/ SO y cupones" of a `Row` or `Kpis` (ml-coupon-campaigns S4, S5b).

    They start from the figure the board shows big (owner 30/12: "tenemos que tener el total con sell out - cupones en
    cupones"): Total Gauss plus the sell out, `ConSo.total_gauss` where one applies (else the sell out is 0). In the
    KPIs that includes the sell out no product carries (`Kpis.sell_out_remanente`), so the rows add up to it less.

    Total Gauss already has the seller-funded coupon taken off (ML's net received amount, `order_metrics` v6), so the
    coupon is never subtracted again. What the coupon campaigns' aportes cover is income and is ADDED: total = Total
    Gauss + sell out + aportes (`cupon_aportes`, `line_aportes`); markup = (the markup population's profit + its sell
    out + its aportes, `m_cupon_aportes`) / its cost. Both follow Total Gauss in every mode ("Publicidad", "Costos
    TP"). A row with no aportes shows its figures c/ SO, or its Total Gauss and markup. None with `sell_in_out` OFF.
    The sorts `total_gauss_cupones` / `markup_cupones` mirror these in SQL (`Board._sell_sort_columns`)."""

    @staticmethod
    def total_gauss(r: Any) -> Optional[Decimal]:
        return None if r.cupon_aportes is None else r.tg + r.sell_out + r.cupon_aportes

    @staticmethod
    def markup(r: Any) -> Optional[Decimal]:
        if r.m_cupon_aportes is None:
            return None
        return markup_of(r.mtg + r.m_sell_out + r.m_cupon_aportes, r.costo)


@dataclass
class Row:
    key: str
    product_item_id: int
    mla: Optional[str]
    title: str = ""
    sku: Optional[str] = None
    marca: Optional[str] = None
    publications_count: int = 0
    # Distinct products of a group row (a "group" view row only).
    products_count: int = 0
    # Operations of a group row in the period (packs or lone orders, each once): only when the page is sorted by
    # them (`sort=operations`, the "group" view) or asks for them (`count_operations`), None otherwise.
    operations: Optional[int] = None
    # The tree level of a node of the "group" view (one of `groups.LEVEL_KINDS`)
    # and what it opens into (a level, or "product"); None on other rows.
    level: Optional[str] = None
    child_level: Optional[str] = None
    # A leaf row of the CSV export: the display names of the levels above the
    # product, top first.
    path: List[str] = field(default_factory=list)
    units: int = 0
    gross: Decimal = Decimal("0")
    # `tg`: every known Total Gauss (what "Total Gauss" shows; with "Costos TP" ON a TP operation counts its known
    # Total TP instead, 0 without a TP cost). `mtg`/`costo`:
    # the markup's numerator/denominator (per-group all-or-nothing).
    tg: Decimal = Decimal("0")
    mtg: Decimal = Decimal("0")
    costo: Decimal = Decimal("0")
    # None: the toggle subtracts ads and the comparison period has days the ads ledger never closed.
    prev_tg: Optional[Decimal] = Decimal("0")
    prev_mtg: Optional[Decimal] = Decimal("0")
    prev_costo: Decimal = Decimal("0")
    # Product Ads cost of the period, net of IVA; None unless the toggle is ON.
    ads_cost: Optional[Decimal] = None
    # "Costos TP" ON only (both None when OFF): the known Total TP of the row's TP-store operations (None when it
    # has none with a TP cost) and how many of its TP-store sold lines lack one (incomplete, never read as 0).
    total_tp: Optional[Decimal] = None
    tp_incompletos: Optional[int] = None
    # "Costos TP" ON only: the TP store's part of `units`, and of `costo` (the TP cost the markup divides by).
    tp_units: Optional[int] = None
    tp_costo: Optional[Decimal] = None
    # `sell_in_out` ON only (all None when OFF, see `ConSo`).
    sell_out: Optional[Decimal] = None
    m_sell_out: Optional[Decimal] = None
    sell_out_pendientes: Optional[int] = None
    sell_out_estimados: Optional[int] = None
    # How many sold lines carry a sell out (`ConSo.applies`).
    sell_out_lineas: Optional[int] = None
    # `sell_in_out` ON only: the coupon campaigns' aportes over Total Gauss and over the markup population
    # (`ConCupones`).
    cupon_aportes: Optional[Decimal] = None
    m_cupon_aportes: Optional[Decimal] = None
    windows: Dict[str, int] = field(default_factory=dict)
    units_24h: int = 0
    last_sale_at: Optional[datetime] = None
    ageing_days: Optional[int] = None
    # `productos_erp.stock` of the row's product; None when unknown.
    stock: Optional[int] = None
    pub: Optional[Pub] = None
    thumbnail: Optional[str] = None
    flags: Set[str] = field(default_factory=set)
    series_units: List[int] = field(default_factory=list)
    series_markup: List[Optional[float]] = field(default_factory=list)
    # canal=fuera|todo only (`canal_of`): where the row's sales come from, "ml", "fuera" or "ambos".
    canal: Optional[str] = None
    # canal=fuera only (`Board.net`): the Venta without VAT (the PDF lines' `precio`); None elsewhere.
    gross_net: Optional[Decimal] = None

    @property
    def markup(self) -> Optional[Decimal]:
        return markup_of(self.mtg, self.costo)

    @property
    def markup_prev(self) -> Optional[Decimal]:
        return markup_of(self.prev_mtg, self.prev_costo)

    @property
    def markup_delta(self) -> Optional[Decimal]:
        if self.markup is None or self.markup_prev is None:
            return None
        return self.markup - self.markup_prev

    # The sort keys `total_gauss_sell` / `markup_sell` are the figures c/ SO (`Board._sell_sort_columns`).
    total_gauss_sell = property(lambda self: ConSo.total_gauss(self))
    markup_sell = property(lambda self: ConSo.markup(self))
    total_gauss_so = property(lambda self: ConSo.total_gauss(self))
    markup_so = property(lambda self: ConSo.markup(self))
    total_gauss_cupones = property(lambda self: ConCupones.total_gauss(self))
    markup_cupones = property(lambda self: ConCupones.markup(self))

    def alerts(self) -> Set[str]:
        return set(self.flags)


@dataclass
class Kpis:
    units: int
    gross: Decimal
    tg: Decimal
    mtg: Decimal
    costo: Decimal
    prev_units: int
    prev_gross: Decimal
    prev_tg: Optional[Decimal]
    prev_mtg: Optional[Decimal]
    prev_costo: Decimal
    rows: int
    with_sales: int
    ageing_avg: Optional[float]
    up_to_30: int
    from_31_to_60: int
    over_60: int
    series_units: List[int]
    series_gross: List[Decimal]
    series_tg: List[Decimal]
    series_markup: List[Optional[float]]
    # Packs or lone orders with a sold line in the period / the comparison period, and per day (`Board._operations`).
    operations: int = 0
    prev_operations: int = 0
    # canal=fuera only (`Board.net`): the Venta without VAT, its comparison period and its daily series.
    gross_net: Optional[Decimal] = None
    prev_gross_net: Optional[Decimal] = None
    series_gross_net: Optional[List[Decimal]] = None
    series_operations: List[int] = field(default_factory=list)
    # Only with the toggle ON.
    ads: Optional["AdsKpis"] = None
    # Only with "Costos TP" ON (see `Row`).
    total_tp: Optional[Decimal] = None
    tp_incompletos: Optional[int] = None
    # Only with `sell_in_out` ON (see `Row`).
    sell_out: Optional[Decimal] = None
    m_sell_out: Optional[Decimal] = None
    sell_out_pendientes: Optional[int] = None
    sell_out_estimados: Optional[int] = None
    # How many sold lines carry a sell out (`ConSo.applies`).
    sell_out_lineas: Optional[int] = None
    # The part of `sell_out` no sale row carries: the monto total campaigns ending in the period (`Board.remanente`);
    # None when none adds anything.
    sell_out_remanente: Optional[Decimal] = None
    # Only with `sell_in_out` ON (see `Row`, `ConCupones`).
    cupon_aportes: Optional[Decimal] = None
    m_cupon_aportes: Optional[Decimal] = None
    # What the seller-funded coupons took off `tg` (`Board._coupon_cost`): told, never subtracted again.
    cupon_costo: Optional[Decimal] = None
    # What the comparison period's own sell out and aportes add to `prev_tg` and `prev_mtg` (`Board._coupon_extras`): the
    # figures of `ConCupones` are compared with that. None when unknown or with no coupon in the period.
    prev_sell_out: Optional[Decimal] = None
    prev_m_sell_out: Optional[Decimal] = None
    prev_cupon_aportes: Optional[Decimal] = None
    prev_m_cupon_aportes: Optional[Decimal] = None
    # "Costos TP" ON only: the part of `cupon_aportes` of the TP-store operations whose Total TP is known.
    tp_cupon_aportes: Optional[Decimal] = None

    @property
    def prev_total_gauss_cupones(self) -> Optional[Decimal]:
        if self.prev_tg is None or self.prev_cupon_aportes is None:
            return None
        return self.prev_tg + self.prev_sell_out + self.prev_cupon_aportes

    @property
    def prev_markup_cupones(self) -> Optional[Decimal]:
        if self.prev_mtg is None or self.prev_m_cupon_aportes is None:
            return None
        return markup_of(self.prev_mtg + self.prev_m_sell_out + self.prev_m_cupon_aportes, self.prev_costo)

    # The sort keys `total_gauss_sell` / `markup_sell` are the figures c/ SO (`Board._sell_sort_columns`).
    total_gauss_sell = property(lambda self: ConSo.total_gauss(self))
    markup_sell = property(lambda self: ConSo.markup(self))
    total_gauss_so = property(lambda self: ConSo.total_gauss(self))
    markup_so = property(lambda self: ConSo.markup(self))
    total_gauss_cupones = property(lambda self: ConCupones.total_gauss(self))
    markup_cupones = property(lambda self: ConCupones.markup(self))


def _moment_day(moment: Any) -> Optional[date]:
    """The business day of a fuera line's moment (`_group_date`: a timestamp on Postgres, text on SQLite)."""
    if moment is None:
        return None
    return moment.date() if isinstance(moment, datetime) else date.fromisoformat(str(moment)[:10])


@dataclass
class ClienteResumen:
    """One customer of the "Clientes" view (`Board.fuera_por_cliente`, PR2 L4-L6, L9). Period figures of the fuera lines
    the board keeps; history (first/last purchase, rhythm) over every loaded document of those rows; `prev_ventas` the
    previous period's Venta without VAT; `condiciones` GBP's sale conditions (`st_id`, named by
    `fuera.condicion_venta_label`) of its purchases in the period, newest first."""

    cliente: str
    nombre: str
    codigo: Optional[str]
    vendedores: List[str]
    unidades: Decimal
    compras: int
    devoluciones_unidades: Decimal
    devoluciones_importe: Decimal
    devoluciones_importe_con_iva: Decimal
    ventas_sin_iva: Decimal
    ventas_con_iva: Decimal
    costo: Decimal
    total_gauss: Decimal
    prev_ventas: Decimal
    primera_compra: Optional[date]
    ultima_compra: Optional[date]
    compras_historicas: int
    condiciones: List[str]
    top_marcas: List[str]
    top_rubros: List[str]


@dataclass
class CompraLinea:
    """One product of a customer's document (`Board.fuera_compras_cliente`): its lines of the same article and brand
    together."""

    articulo: str
    marca: Optional[str]
    unidades: Decimal
    importe_sin_iva: Decimal
    importe_con_iva: Decimal


@dataclass
class CompraCliente:
    """One document of a customer in the period (Daniela D1: what it bought, how much and when); a credit note
    (`devolucion`) is a return, its figures negative."""

    operacion_id: int
    fecha: Optional[date]
    documento: str
    devolucion: bool
    vendedor: Optional[str]
    lineas: List[CompraLinea]


@dataclass
class VendedorResumen:
    """One row of "Resumen por vendedor" (`Board.fuera_por_vendedor`); `vendedor` None = the total of them all."""

    vendedor: Optional[str]
    operaciones: int
    unidades: Decimal
    clientes: int
    consumidor_final_operaciones: int
    ventas_sin_iva: Decimal
    ventas_con_iva: Decimal
    costo: Decimal
    total_gauss: Decimal


@dataclass
class FueraKpis:
    """The "Por fuera" KPI block (vpf-metricas-canal-fe C3, `Board.fuera_kpis`): over the fuera lines of the period
    of the rows the board keeps."""

    comprobantes: int
    # [(tipo, letra, documents)], by tipo and letra.
    por_tipo: List[Tuple[str, str, int]]
    recargo_cheque: Decimal
    sin_producto_lineas: int
    sin_producto_monto: Decimal
    # The same lines' Venta without VAT (metricas-fuera-iva).
    sin_producto_monto_net: Decimal
    otro_costo: str
    otro_margin: Decimal
    otro_costo_total: Decimal
    # (created_at, empresa, vendedor) of the newest upload with a detailed report; None when there is none.
    ultimo_pdf: Optional[Tuple[datetime, str, Optional[str]]]


@dataclass
class CanalSums:
    units: int
    gross: Decimal
    tg: Decimal
    mtg: Decimal
    costo: Decimal


def canal_of(ml_sold: Any, fuera_sold: Any, ml_pairs: Any, fuera_pairs: Any) -> str:
    """Where a row's sales come from (C3 `rows[].canal`): the channels with a sale (units or Venta) in the period;
    a row without any sale in the period goes by the channels of its pairs."""
    ml, fuera_ = bool(ml_sold), bool(fuera_sold)
    if not ml and not fuera_:
        ml, fuera_ = bool(ml_pairs), bool(fuera_pairs)
    if ml and fuera_:
        return "ambos"
    return "fuera" if fuera_ else "ml"


@dataclass
class ShippingRow:
    """The period's sales of one shipping type (`Board.by_shipping`)."""

    modo: str
    operations: int
    units: int
    gross: Decimal


@dataclass(frozen=True)
class ShippingSplit:
    """A publication's 7d / 30d window units shipped by Full and the rest (`Board.units_by_fulfillment`); the
    unknown shipping is inside ERP and also counted apart."""

    full_7d: int = 0
    full_30d: int = 0
    erp_7d: int = 0
    erp_30d: int = 0
    unknown_7d: int = 0
    unknown_30d: int = 0


@dataclass
class AdsKpis:
    """The period's Product Ads of the KPI rows. Money is Decimal: `cost_api` as the API reports it (what the
    ratios use), `cost_total` ML's gross cost net of IVA, `contribution` the brand contributions covering part of
    it and `subtracted_total` what actually came off the Total Gauss and markup KPIs (Product Ads net of
    `contribution`, plus Display and Brand under `todo`)."""

    cost_total: Decimal
    cost_api: Decimal
    prints: int
    clicks: int
    direct_amount: Decimal
    indirect_amount: Decimal
    direct_units: int
    indirect_units: int
    organic_units: int
    organic_amount: Decimal
    # What the request asked for and what the view could honestly apply ("mla" | "todo").
    requested: str = "mla"
    applied: str = "mla"
    # Product Ads net (of IVA and of the brand contributions) + the account-level spend subtracted from the KPI
    # totals.
    subtracted_total: Decimal = Decimal("0")
    # The brand contributions covering part of `cost_api`, same basis (ml-ads-brand-contribution S9).
    contribution: Decimal = Decimal("0")
    # The part of `cost_api` on item rows with no campaign (NULL or 0): no contribution can cover it, so it always
    # comes off whole (ml-ads-aportes-robust S8).
    no_campaign: Decimal = Decimal("0")
    # The Product Ads that came off the totals: `cost_api` net of IVA and of `contribution` (the S4 waterfall).
    net: Decimal = Decimal("0")
    coverage: Optional["AdsCoverage"] = None
    # Only in the unfiltered view: spend that no row owns.
    unattributed: Optional["AdsUnattributed"] = None


@dataclass
class AdsCoverage:
    """What the ads ledger admits about the range: `available` is whether any trusted day exists, the days are
    `ml_ads.read.CoverageDay`s (a missing day is never zero spend)."""

    available: bool
    data_through: Optional[date]
    missing_days: List[Any]
    mismatch_days: List[Any]


@dataclass
class AdsUnattributed:
    sin_producto_cost: Decimal
    account_level: "AccountLevel"
    subtracted: bool
    # ML's gross Product Ads cost of the "sin producto" MLAs, API basis (the S4 waterfall's "sin producto" line).
    sin_producto_api: Decimal = Decimal("0")


@dataclass
class AccountLevel:
    """Display and Brand Ads of the period and of its comparison period (account level, never on a row).

    `display_net` is what comes off the totals: Display net of IVA and of the Display brand contributions
    (`display_contribution`, ml-ads-display-contributions S2); `display_api` stays ML's gross."""

    display_api: Decimal
    display_net: Decimal
    brand: Decimal
    prev_display_net: Decimal
    prev_brand: Decimal
    display_contribution: Decimal = Decimal("0")
    prev_display_contribution: Decimal = Decimal("0")


@dataclass
class Facets:
    stores: Dict[str, int]
    stores_total: int
    pub_status: Dict[str, int]
    pub_type: Dict[str, int]
    alerts: Dict[str, int]
    stock: Dict[str, int]
    ageing: Dict[str, int]
    # Cross-filtered marca / categoría / subcategoría / PM options: each list
    # under every other filter (stores included), never its own.
    product: ProductFacetOptions = field(default_factory=ProductFacetOptions)
    # The store buckets that still hold rows under every filter but the store one: a store chip there selects
    # rows even when it counts 0 operations in the period.
    stores_with_rows: List[str] = field(default_factory=list)


CENT = Decimal("0.01")


def cents(value: Any) -> Decimal:
    """A money sum rounded to the cent, once, at the end -- Ventas ML sums
    2-decimal values, so its totals are exact cents; the board's per-item
    shares (33.33...) are exact only once the total is rounded."""
    return Decimal(str(value or 0)).quantize(CENT, ROUND_HALF_UP)


def _nullable_cents(value: Any) -> Optional[Decimal]:
    """A money sum that may honestly be unknown, rounded to the cent: NULL stays NULL (never 0). A
    previous-period sum is NULL when ads are subtracted and the comparison has unledgered days; Total TP is NULL
    when no TP-store operation has a known Total TP."""
    return None if value is None else cents(value)


def _round1(value: Optional[Decimal]) -> Optional[float]:
    return None if value is None else round(float(value), 1)


# ── The query builder ────────────────────────────────────────────


class Board:
    """One request's worth of board SQL. Construct once per request (it
    fixes the clock and resolves the PM pairs up front, once)."""

    def __init__(
        self,
        db: Session,
        f: BoardFilter,
        product_item_id: Optional[int] = None,
        scope: Sequence[str] = (),
        through_leaves: bool = False,
        *,
        scope_pairs: Optional[Sequence[Tuple[str, str]]],
        kind_first: bool = False,
        compare_coupons: bool = False,
    ):
        """`scope_pairs` is REQUIRED (keyword-only, no default): every caller must
        choose the visibility explicitly, so a call site that forgets it fails
        closed with a TypeError instead of silently seeing everything. It is the
        CALLER's visibility, resolved server-side (never
        from the query): `None` = full view (an explicit choice), `[]` sees nothing, otherwise
        only the products whose upper-cased (marca, categoría) is one of the
        pairs. The pairs MUST come from `pm_scope` (upper-cased by the database,
        as the board compares them with SQL `upper()`): never upper-case them
        in Python, which differs from SQL `upper()` on accents. It bounds the per-item base, so every read below is bounded.

        `scope` is the PATH of a node of the "group" view under
        `f.dimension`: the keys of levels 0..n-1. The "group" view then reads
        the nodes one level below it (`group_page`); with a path as deep as the
        tree has group levels, the board's product rows are the node's
        PRODUCTS, each summing only the pairs of the node, for the products
        that pass every filter as a whole (see `filtered_pairs`).
        `through_leaves` reads the keys of every level (the CSV export).
        `kind_first` orders the rows by listing kind (Clásica, 3/6/9/12 cuotas) before the requested sort: a
        product's publication sub-rows. `compare_coupons`: `kpis` tells the comparison period's coupon figures too; only
        that reads that period's aportes, so the reads with no KPIs (a node, the export's pages) do not pay for it."""
        self.db = db
        self.kind_first = kind_first
        self.f = f
        # The sales read (`BoardFilter.canal`). A publication row is an ML publication: by publication only the ML
        # lines are read, whatever the canal (vpf-metricas-canal S10; fuera alone is refused before, 422).
        self.canal = "ml" if f.group_by == "publication" else f.canal
        self.fuera_scope = fuera.FueraScope(
            costo=f.costo, empresas=f.empresas, vendedores=f.vendedores, alcance=f.alcance_vendedores
        )
        # The row alerts this board computes: ML's, plus "sin producto" when it reads fuera lines.
        self.alert_names = (ALERTS if self.canal == "ml" else ALERTS_FUERA) + (
            (SIN_COSTO_ALERT,) if f.costos_tp else ()
        )
        # The Venta without VAT next to the one with it (metricas-fuera-iva): only por fuera alone has it (ML's Venta
        # has no such figure, so canal=todo never mixes them).
        self.net = self.canal == "fuera"
        # Whether this request subtracts the ads (the router already refused
        # the toggle without `ml_metricas.ver_ganancia`). OFF changes nothing. The ads are ML's: por fuera alone
        # has none to subtract.
        self.ads = f.restar_publicidad and self.canal != "fuera"
        # "Costos TP": the TP store group's operations take the TP cost. OFF changes nothing.
        self.tp = f.costos_tp
        # Sell out next to the figures without it. OFF changes nothing.
        self.sell = f.sell_in_out
        # The coupon campaigns' aportes next to Total Gauss (`ConCupones`): with sell out only.
        self.cupones = f.sell_in_out and f.cupones
        # Whether the comparison period's coupon figures can be told: asked for, and no aportes failed to be read
        # (`_line_aportes`).
        self.compare_coupons = compare_coupons
        self.product_item_id = product_item_id
        self.scope = tuple(scope)
        self.scope_pairs = None if scope_pairs is None else [tuple(pair) for pair in scope_pairs]
        # The ads of MLAs no product owns count (and get their own rows) only in the whole, unfiltered board.
        self.ads_unattributed = self.ads and is_unfiltered(f, self.scope_pairs)
        # Position 2 of the toggle: honoured only where account-level spend can honestly be carried.
        self.ads_all = f.restar_todo and self.ads_unattributed
        self.account: Optional[AccountLevel] = None
        self.prev_account_covered = False
        self.levels = grouping.levels_of(f.dimension)
        # The levels above the products: how many keys a path can hold.
        self.group_levels = len(self.levels) - 1
        if len(self.scope) > self.group_levels:
            raise ValueError(f"A path under {f.dimension!r} has at most {self.group_levels} keys: {self.scope!r}")
        # The pair table carries the keys of the levels the request filters or
        # groups on: the scope plus the level being read.
        self.key_levels = self.group_levels if through_leaves else min(len(self.scope) + 1, self.group_levels)
        self._unscoped_depth = 0
        self._survivors_cte: Optional[Any] = None
        # The materialized row tables of this request, by how the pairs are read.
        self._row_tables: Dict[Tuple[str, bool], Any] = {}
        self._member_tables: Dict[Tuple[str, bool], Any] = {}
        self._table_seq = 0
        self.sqlite = db.get_bind().dialect.name == "sqlite"
        # Read the persisted sold lines (`ml_sale_lines`) instead of deriving them
        # live: behind a flag, PostgreSQL only (the table is written by the drain).
        self.use_lines = reads_persisted_lines(self.sqlite)
        # The rows' unit is the PRODUCT in the product and "group" views (the
        # latter sums them afterwards); only "publication" rows are MLAs.
        self.by_pub = f.group_by == "publication"
        self.now = now_utc()
        self.today = self.now.astimezone(BUSINESS_TZ).date()
        self.prev_from, self.prev_to = previous_period(f)
        self.window_from = {name: f.date_to - timedelta(days=days - 1) for name, days in WINDOWS}
        self.series_from = f.date_to - timedelta(days=SERIES_DAYS - 1)
        self.since_24h = self.now - timedelta(hours=24)
        self.pm_pairs = _resolve_pm_pairs(db, f.pms) if f.pms else None
        # Set by `__enter__` when the filter restricts the MLAs.
        self.mla_set: Optional[Any] = None
        # Set by `__enter__` when an MLA set, the scope or the search text bounds the groups read.
        self.touched: Optional[Any] = None
        # Set by `__enter__` with the toggle ON: the ads temp table and whether the ledger covers the comparison.
        self.ads_lines: Optional[Any] = None
        self.prev_ads_covered = False

    # ── dialect helpers ──

    def _date_of(self, expr):
        # The ERP mirror's datetimes are naive LOCAL (business) times: their
        # calendar day is read as-is.
        return func.date(expr) if self.sqlite else cast(expr, Date)

    def _days_since(self, day_expr):
        if self.sqlite:
            return func.julianday(literal(self.today.isoformat())) - func.julianday(day_expr)
        return literal(self.today, Date) - day_expr

    def _day(self, value: date):
        return literal(value, Date)

    # ── building blocks ──

    def _pub(self, mlas: Any = None):
        """Each MLA's current publication row (newest `mlp_id`), with its
        status/type/store resolved in SQL. `mlas` (a one-column select)
        narrows it to those MLAs: a product's sub-rows never read every
        publication."""
        latest = select(func.max(M.mlp_id)).where(M.mlp_publicationID.isnot(None))
        if mlas is not None:
            latest = latest.where(M.mlp_publicationID.in_(mlas))
        latest = latest.group_by(M.mlp_publicationID)
        status = case(
            *((M.mlp_lastStatusID == sid, literal(name)) for sid, name in ML_PUBLICATION_STATUS_MAP.items()),
            (
                and_(M.mlp_lastStatusID.isnot(None), M.mlp_lastStatusID != 0),
                literal("status_") + cast(M.mlp_lastStatusID, String),
            ),
            (M.mlp_Active.is_(True), literal("active")),
            (M.mlp_Active.is_(False), literal("paused")),
            else_=None,
        )
        listing = case(
            *((M.mlp_listing_type_id == raw, literal(name)) for raw, name in LISTING_TYPES.items()),
            else_=M.mlp_listing_type_id,
        )
        # The kind (Clásica, 3/6/9/12 cuotas) is ML's: `ml_items` holds the type, the campaign tags and the
        # sale-term campaign the mirror lacks; a publication not there yet falls back to the mirror's type.
        # SQLite (tests) has no tags array to read: the type alone.
        source = M.__table__
        if self.sqlite:
            kind = listing_kind_from_type(M.mlp_listing_type_id)
        else:
            # A Core alias, never the ORM entity: the Postgres fixtures run the Board while the shared Column types
            # are patched for SQLite, and an ORM alias built then could leave `ml_items` mapped with those types.
            item = MlItem.__table__.alias("kind_item")
            source = source.outerjoin(item, item.c.item_id == M.mlp_publicationID)
            kind = listing_kind(
                func.coalesce(item.c.listing_type_id, M.mlp_listing_type_id), item.c.tags, item.c.installments_campaign
            )
        return (
            select(
                M.mlp_publicationID.label("mla"),
                M.item_id.label("item_id"),
                M.mlp_official_store_id.label("store_id"),
                status.label("status"),
                listing.label("listing_type"),
                kind.label("listing_kind"),
                func.coalesce(M.mlp_catalog_listing, false()).label("is_catalog"),
                func.coalesce(M.mlp_is4FulFillment, false()).label("is_full"),
                M.mlp_itemTitle.label("title"),
                M.mlp_thumbnail.label("thumbnail"),
                self._date_of(func.coalesce(M.mlp_start_time, M.mlp_creationDate)).label("start_day"),
            )
            .select_from(source)
            .where(M.mlp_id.in_(latest), *([M.mlp_publicationID.in_(mlas)] if mlas is not None else []))
            .subquery("pub")
        )

    def _ranges(self):
        """The accreditation timestamps the request reads, as UTC ranges: the
        period through `date_to` and its 30-day windows and 90-day series,
        the comparison period, and the rolling 24h."""
        f = self.f
        first = min(f.date_from, self.window_from["30d"], self.series_from)
        return [day_bounds(first, f.date_to), day_bounds(self.prev_from, self.prev_to), (self.since_24h, None)]

    def _in_mla_set(self, query: Any, mla_column: Any) -> Any:
        """Restrict `query` to the request's MLA set -- a no-op (the very same
        query object) when the filter carries no `mla_source`."""
        if self.mla_set is None:
            return query
        return query.where(mla_column.in_(select(self.mla_set.c.mla)))

    def _small(self, query: Any) -> Optional[List[Any]]:
        """The values of a one-column `query` when there are at most
        `PUSHDOWN_MAX_IDS` of them, else `None`: a selection that wide does not
        bound the read (every order would be touched anyway) and checking it
        against millions of lines would only add cost."""
        values = self.db.execute(query.limit(PUSHDOWN_MAX_IDS + 1)).scalars().all()
        return None if len(values) > PUSHDOWN_MAX_IDS else values

    def _text_predicates(self) -> List[LinePredicate]:
        """The sold lines the search could keep, as alternatives (any one
        keeps the group): lines of an MLA whose own fields match (any
        publication row of the MLA, not just the newest), or of a product whose
        own fields match -- the very `search_parts` the pair filter runs, so the
        result is a superset and that exact filter still runs afterwards. `[]`
        when there is no search or it is too broad to bound the read."""
        term = self.f.q
        if term is None:
            return []
        exact = [term.value] if term.kind == "item_id" else [f"MLA{term.value}"] if term.kind == "digits" else []
        if term.kind in ("item_id", "promo"):  # no product side, and the MLAs are known
            mlas = exact or sorted(term.mlas or ())
            if len(mlas) > PUSHDOWN_MAX_IDS:
                return []
            return [lambda item, cost: item.item_id.in_(mlas)]
        mirror = SearchFields(
            item_id=M.mlp_publicationID,
            title=M.mlp_itemTitle,
            skus=item_skus(M.mlp_publicationID),
            item_in=self._mla_in(M.mlp_publicationID),
        )
        own, product = search_parts(term, P, mirror)
        # Cheapest first, and stop at the first one too broad to bound the read.
        products = self._small(select(P.item_id).where(product).distinct())
        if products is None:
            return []
        titles = self._small(select(M.mlp_publicationID).where(M.mlp_publicationID.isnot(None), own).distinct())
        if titles is None:
            return []
        # The pair filter reads the SKUs from `ml_items` by MLA, mirrored or not: an MLA only there must be read too.
        item = MlItem.__table__
        listed = SearchFields(
            item_id=item.c.item_id,
            title=item.c.title,
            skus=item_skus(item.c.item_id),
            item_in=self._mla_in(item.c.item_id),
        )
        skus = self._small(select(item.c.item_id).where(search_parts(term, P, listed)[0]).distinct())
        if skus is None:
            return []
        mlas = sorted({*titles, *skus, *exact})
        return [
            lambda item, cost: item.item_id.in_(mlas),
            lambda item, cost: cost.producto_item_id.in_(products),
        ]

    def _mla_in(self, column: Any) -> Any:
        """`SearchFields.item_in` on an MLA `column`: one array parameter on Postgres (a promotion can hold thousands
        of MLAs), a plain IN on SQLite."""

        def item_in(mlas: frozenset) -> Any:
            if not mlas:
                return false()
            if self.sqlite:
                return column.in_(sorted(mlas))
            return column == any_(literal(sorted(mlas), ARRAY(String)))

        return item_in

    def _line_predicates(self) -> Optional[List[LinePredicate]]:
        """The sold lines any filter that applies to EVERY chip count could
        keep, as predicates over (item, cost): the MLA restriction, the caller's
        PM scope and the search text. `None` = nothing bounds the read. Only
        the filters narrow enough to bound it are used (an empty scope sees
        nothing, and bounds it to nothing). The brand, store, status and type
        filters are NOT here: each chip count clears its own axis and needs the
        sales of the pairs that axis hides."""
        common: List[LinePredicate] = []
        if self.mla_set is not None:
            mlas = self._small(select(self.mla_set.c.mla))
            if mlas is not None:
                common.append(lambda item, cost: item.item_id.in_(mlas))
        if self.scope_pairs is not None:
            visible = (
                self._small(
                    select(P.item_id).where(tuple_(func.upper(P.marca), func.upper(P.categoria)).in_(self.scope_pairs))
                )
                if self.scope_pairs
                else []
            )
            if visible is not None:
                common.append(lambda item, cost: cost.producto_item_id.in_(visible))
        by_text = self._text_predicates()
        if not common and not by_text:
            return None

        def together(extra: Optional[LinePredicate]) -> LinePredicate:
            return lambda item, cost: and_(*(p(item, cost) for p in common), *([extra(item, cost)] if extra else []))

        return [together(alt) for alt in by_text] if by_text else [together(None)]

    def _touched(self) -> Optional[Any]:
        """A select of the touched groups' keys, or `None` (read everything)."""
        return None if self.touched is None else select(self.touched.c.group_key)

    def _lines_source(self):
        """The base summed per (product, MLA, business day) over `_ranges`:
        what every period/window total, the KPI series and the 90-day
        sparklines read. `u24` is the part accredited in the last 24h -- a
        SUBSET of the day's units by construction."""
        # The MLA set bounds the PERSISTED read inside its table scan (never rely on Postgres pushing the outer
        # filter below into the lines subquery): each `ml_sale_lines` row is a settled per-line fact, its pack's
        # shares and all-or-nothing markup already applied, so dropping the other MLAs' lines changes none of the
        # kept ones. The LIVE derivation is never narrowed by MLA: it computes those shares and that rule, so it
        # needs every member of each group, and only the touched (whole) groups bound it. Pinned by
        # `test_row_metrics_postgres.TestAPackPartlyInsideTheMlaSet`.
        lines = self._read_lines(self._ranges(), tp=self.tp, keyed=self.sell, net=self.net)
        tg = func.sum(lines.c.tg).label("tg")
        markup = [func.sum(lines.c.mtg).label("mtg"), func.sum(lines.c.mcosto).label("mcosto")]
        source, sell, tp, is_tp = lines, [], None, None
        if self.tp:
            tp, is_tp = self._tp_join()
        if self.sell:
            source, sell = self._sell_line_sums(lines, is_tp)
        if self.tp:
            source = source.outerjoin(tp, list(tp.c)[0] == lines.c.mla)
            tg, markup = self._tp_line_sums(lines, is_tp)
        return self._in_mla_set(
            select(
                lines.c.product,
                lines.c.mla,
                lines.c.day,
                func.sum(lines.c.qty).label("units"),
                func.sum(lines.c.gross).label("gross"),
                *([func.sum(lines.c.gross_net).label("gross_net")] if self.net else []),
                tg,
                *markup,
                *sell,
                func.sum(case((lines.c.group_date >= self.since_24h, lines.c.qty), else_=0)).label("u24"),
                func.max(lines.c.group_date).label("last_at"),
            ).select_from(source),
            lines.c.mla,
        ).group_by(lines.c.product, lines.c.mla, lines.c.day)

    def _read_lines(
        self, ranges: List[Any], *, tp: bool = False, keyed: bool = False, ml_only: bool = False, net: bool = False
    ) -> Any:
        """The sold lines of `ranges` from the request's line source, bounded as `_lines_source` explains: the ML
        ones, the fuera ones (`fuera.fuera_lines`, same columns) or both (`BoardFilter.canal`). `ml_only`: the ML
        lines whatever the canal (what only an ML sale has, e.g. its shipping). `net` (canal=fuera only): also the
        Venta without VAT (`gross_net`)."""
        canal = "ml" if ml_only else self.canal
        if canal == "fuera":
            return self._fuera_lines(ranges, tp=tp, keyed=keyed, net=net).subquery("lines")
        pushdown = self.use_lines and self.mla_set is not None
        ml = lines_source(
            sqlite=self.sqlite,
            ranges=ranges,
            product=self.product_item_id,
            groups=self._touched(),
            mlas=select(self.mla_set.c.mla) if pushdown else None,
            tp=tp,
            keyed=keyed,
        )
        if canal == "ml":
            return ml
        # "todo": each line with its own rule (S3), the money summed afterwards like any other line.
        return union_all(select(*ml.c), self._fuera_lines(ranges, tp=tp, keyed=keyed)).subquery("lines")

    def _fuera_lines(self, ranges: List[Any], *, tp: bool, keyed: bool, net: bool = False) -> Any:
        return fuera.fuera_lines(
            self.fuera_scope,
            sqlite=self.sqlite,
            ranges=ranges,
            product=self.product_item_id,
            keyed=keyed,
            tp=tp,
            net=net,
        )

    def _publications_count(self, mla: Any) -> Any:
        """A row's distinct publications: a fuera pair (`fuera.FUERA_MLA`) is none."""
        if self.canal == "ml":
            return func.count(func.distinct(mla))
        return func.count(func.distinct(case((mla != fuera.FUERA_MLA, mla))))

    def _ml_only_condition(self, t: Any, condition: Any) -> Any:
        """A publication filter (store, status, type) narrows the ML pairs only: a fuera pair has no publication and
        passes (vpf-metricas-canal S10)."""
        if self.canal == "ml":
            return condition
        return or_(t.c.mla == fuera.FUERA_MLA, condition)

    def _canal_columns(self, pairs: Any) -> List[Any]:
        """canal=fuera|todo: the per-row counts `canal_of` reads (pairs of each channel, and those with a sale)."""
        if self.canal == "ml":
            return []
        es_fuera = pairs.c.mla == fuera.FUERA_MLA
        vendio = or_(pairs.c.units != 0, pairs.c.gross != 0)

        def count(cond: Any, name: str) -> Any:
            return func.sum(case((cond, 1), else_=0)).label(name)

        return [
            count(and_(~es_fuera, vendio), "c_ml_sold"),
            count(and_(es_fuera, vendio), "c_fuera_sold"),
            count(~es_fuera, "c_ml"),
            count(es_fuera, "c_fuera"),
        ]

    def _canal_of(self, r: Any) -> Optional[str]:
        if self.canal == "ml":
            # canal=todo by publication reads the ML lines only: its rows are ML publications.
            return None if self.f.canal == "ml" else "ml"
        return canal_of(r["c_ml_sold"], r["c_fuera_sold"], r["c_ml"], r["c_fuera"])

    def _sell_line_sums(self, lines: Any, is_tp: Any = None) -> Tuple[Any, List[Any]]:
        """Sell out per sold line (`venta_ref` = its `item_row_id`, under the line's own channel: 'ml', or 'fuera'
        for a fuera line, whose `item_row_id` is its PDF line id; diagnosis 4c): `(the lines joined to it, its
        sums)`. A line's sell out is in ARS like the sell-out screen (`resumen.ARS_FILA`); a USD row without its rate
        leaves the line's sell out unknown (pending, never partial nor 0), a campaign whose rate is still an estimate
        makes it estimated. Only the lines inside Total Gauss count (a line whose Total Gauss is not known yet, or
        being recomputed, reads 0 in both line sources): its sell out would read as profit without the sale's.
        `m_sell_out` keeps only the lines inside the markup population. No sell in (Costo SI T5 PR B, L24): costo SI
        already holds it, so the per-sale `sell_in_consumos` / `sell_in_bono_consumos` rows are never read."""
        so, campana = SellOutConsumo, SellOutCampana
        sin_tasa = func.sum(case((and_(campana.moneda != "ARS", so.tc_venta.is_(None)), 1), else_=0))
        estimado = and_(campana.moneda == "USD", campana.tc_modo == "al_cobro", campana.tipo_cambio.is_(None))
        sell_out = (
            select(
                so.canal,
                so.venta_ref,
                case(
                    (sin_tasa > 0, None), else_=func.sum(case((campana.moneda == "ARS", so.monto), else_=ARS_FILA))
                ).label("ars"),
                sin_tasa.label("sin_tasa"),
                func.sum(case((estimado, 1), else_=0)).label("estimados"),
            )
            .join(campana, campana.id == so.campana_id)
            .where(so.canal.in_(("ml", "fuera")))
            .group_by(so.canal, so.venta_ref)
            .subquery("line_sell_out")
        )
        canal = case((lines.c.mla == fuera.FUERA_MLA, literal("fuera")), else_=literal("ml"))
        joined = lines.outerjoin(sell_out, and_(sell_out.c.venta_ref == lines.c.item_row_id, sell_out.c.canal == canal))
        # A line with a KNOWN Total Gauss -- a real 0 included -- takes its sell out (audit A3). With "Costos TP"
        # (`is_tp`: the line's MLA is in the TP group) a TP line's total and markup population are its TP ones.
        in_gauss, in_markup = self._in_gauss(lines, is_tp), lines.c.mcosto > 0
        if is_tp is not None:
            in_markup = case((is_tp, func.coalesce(lines.c.mcosto_tp, 0) > 0), else_=lines.c.mcosto > 0)
        sell_out_ars = func.coalesce(sell_out.c.ars, 0)
        sums = [
            func.sum(case((in_gauss, sell_out_ars), else_=0)).label("sell_out"),
            func.sum(case((in_markup, sell_out_ars), else_=0)).label("m_sell_out"),
            func.sum(case((and_(in_gauss, sell_out.c.sin_tasa > 0), 1), else_=0)).label("sell_out_pendientes"),
            func.sum(case((and_(in_gauss, sell_out.c.sin_tasa == 0, sell_out.c.estimados > 0), 1), else_=0)).label(
                "sell_out_estimados"
            ),
            func.sum(case((and_(in_gauss, sell_out.c.venta_ref.isnot(None)), 1), else_=0)).label("sell_out_lineas"),
        ]
        if not self.cupones:
            return joined, sums
        # Coupon-campaign aportes (`ConCupones`): income, added where the line's profit is counted.
        coupon = self._coupon_aportes_source()
        if coupon is None:
            cupon = literal(0, Numeric(18, 6))
        else:
            # `line_aportes` keys by (order, MLA): an order selling two lines of one MLA shares it between them.
            per_line = (
                select(lines.c.order_id, lines.c.mla, func.count().label("n"))
                .group_by(lines.c.order_id, lines.c.mla)
                .subquery("coupon_line_count")
            )
            joined = joined.outerjoin(
                coupon, and_(coupon.c.order_id == lines.c.order_id, coupon.c.item_id == lines.c.mla)
            ).outerjoin(per_line, and_(per_line.c.order_id == lines.c.order_id, per_line.c.mla == lines.c.mla))
            cupon = func.coalesce(coupon.c.aporte / per_line.c.n, 0)
        if is_tp is not None:
            in_total_tp = and_(is_tp, lines.c.tg_tp.isnot(None))
            sums.append(func.sum(case((in_total_tp, cupon), else_=0)).label("tp_cupon_aportes"))
        return joined, sums + [
            func.sum(case((in_gauss, cupon), else_=0)).label("cupon_aportes"),
            func.sum(case((in_markup, cupon), else_=0)).label("m_cupon_aportes"),
        ]

    def _coupon_aportes_source(self) -> Optional[Any]:
        """The coupon campaigns' aportes of the sold lines of the period and, with `compare_coupons`, of its
        comparison's (`line_aportes`: per order and MLA), as a small inline table the lines join; None when no line takes
        any (one cheap statement per period) or por fuera alone (no ML sale). Each period spreads its own aportes, so the
        comparison is the figure that period shows by itself; a day in both (a 366-day period against a year back) keeps the
        period's."""
        if self.canal == "fuera":
            return None
        previous = self._line_aportes(self.prev_from, self.prev_to) if self.compare_coupons else {}
        aportes = {**previous, **self._line_aportes(self.f.date_from, self.f.date_to)}
        if not aportes:
            return None
        data = [
            (order_id, item_id, value.quantize(Decimal("0.000001")))
            for (order_id, item_id), value in sorted(aportes.items())
        ]
        if self.sqlite:
            selects = [
                select(
                    literal(o, BigInteger).label("order_id"),
                    literal(i, String).label("item_id"),
                    literal(a, Numeric(18, 6)).label("aporte"),
                )
                for o, i, a in data
            ]
            return (union_all(*selects) if len(selects) > 1 else selects[0]).subquery("line_coupon_aportes")
        return values(
            column("order_id", BigInteger),
            column("item_id", String),
            column("aporte", Numeric(18, 6)),
            name="line_coupon_aportes",
        ).data(data)

    def _line_aportes(self, desde: date, hasta: date) -> Dict[Tuple[int, str], Decimal]:
        """`line_aportes` once per request (the CSV export builds one Board per page); a failure leaves the figures at
        Total Gauss instead of taking the board down, and is logged: the two periods are then not compared
        (`compare_coupons`). A fixed price when no coupon contribution touches the period: one lookup per Board, never
        cached."""
        cache = self.db.info.setdefault("ml_coupon_line_aportes", {})
        period = (desde, hasta)
        aportes = cache.get(period)
        if aportes is None:
            try:
                aportes = line_aportes(self.db, *period)
            except SQLAlchemyError:
                logger.exception("coupon line aportes failed for %s..%s", *period)
                self.compare_coupons = False
                aportes = {}
            if aportes:
                cache[period] = aportes
        return aportes

    def _tp_mlas(self) -> Any:
        """The MLAs whose CURRENT publication is in the TP store group (`mlas_in_stores`)."""
        return mlas_in_stores(self.f.tp_store_ids)

    def _tp_join(self) -> Tuple[Any, Any]:
        """The TP MLAs as a hashed LEFT JOIN target (one row per MLA: the newest publication) and the condition
        "this line's MLA is one of them". Never `mla IN (...)` in the sums: inside an aggregate's CASE that
        subquery is not hashed and is re-scanned for EVERY sold line (`test_board_filter_plans_postgres`)."""
        tp = self._tp_mlas().distinct().subquery("tp_mlas")
        return tp, list(tp.c)[0].isnot(None)

    @staticmethod
    def _in_gauss(lines: Any, is_tp: Any = None) -> Any:
        """Whether Total Gauss counts the line's profit; with "Costos TP" (`is_tp`) a TP line's is its TP one."""
        if is_tp is None:
            return lines.c.tg_known
        return case((is_tp, lines.c.tg_tp.isnot(None)), else_=lines.c.tg_known)

    def _tp_line_sums(self, lines: Any, is_tp: Any) -> Tuple[Any, List[Any]]:
        """ "Costos TP": the total and markup sums of a TP-store MLA come from its TP shares, everyone else's
        stay (owner 2026-12-11: the main total follows the cost). A TP line without a TP cost (NULL share) counts
        nothing and leaves the markup population, like a group without Total Gauss does; `tg_tp` sums only the
        KNOWN Total TP of TP-store lines (NULL when there is none) and `tp_incompletos` counts the TP-store lines
        that lack it; `tp_units` and `tp_costo` are the TP-store part of the units and of `mcosto`. `(the total, the other sums)`; the caller joins the source to `_tp_join`."""
        tg = func.coalesce(func.sum(case((is_tp, lines.c.tg_tp), else_=lines.c.tg)), 0).label("tg")
        return tg, [
            func.coalesce(func.sum(case((is_tp, lines.c.mtg_tp), else_=lines.c.mtg)), 0).label("mtg"),
            func.coalesce(func.sum(case((is_tp, lines.c.mcosto_tp), else_=lines.c.mcosto)), 0).label("mcosto"),
            func.sum(case((is_tp, lines.c.tg_tp))).label("tg_tp"),
            func.sum(case((and_(is_tp, lines.c.tg_tp.is_(None)), 1), else_=0)).label("tp_incompletos"),
            func.sum(case((is_tp, lines.c.qty), else_=0)).label("tp_units"),
            func.coalesce(func.sum(case((is_tp, lines.c.mcosto_tp))), 0).label("tp_costo"),
        ]

    def _agg(self):
        """ONE pass over the request's lines, per (product, MLA): the period,
        the comparison period, the 3/7/15/30-day windows and the 24h."""
        f, L = self.f, self.lines

        def total(col, start: date, end: date):
            return func.coalesce(func.sum(case((L.c.day.between(self._day(start), self._day(end)), col), else_=0)), 0)

        cols = [
            L.c.product.label("product"),
            L.c.mla.label("mla"),
            total(L.c.units, f.date_from, f.date_to).label("units"),
            total(L.c.gross, f.date_from, f.date_to).label("gross"),
            total(L.c.tg, f.date_from, f.date_to).label("tg"),
            total(L.c.mtg, f.date_from, f.date_to).label("mtg"),
            total(L.c.mcosto, f.date_from, f.date_to).label("costo"),
            total(L.c.units, self.prev_from, self.prev_to).label("prev_units"),
            total(L.c.gross, self.prev_from, self.prev_to).label("prev_gross"),
            total(L.c.tg, self.prev_from, self.prev_to).label("prev_tg"),
            total(L.c.mtg, self.prev_from, self.prev_to).label("prev_mtg"),
            total(L.c.mcosto, self.prev_from, self.prev_to).label("prev_costo"),
            *(total(L.c.units, start, f.date_to).label(f"w{name}") for name, start in self.window_from.items()),
            func.coalesce(func.sum(L.c.u24), 0).label("u24"),
        ]
        if self.net:
            cols += [
                total(L.c.gross_net, f.date_from, f.date_to).label("gross_net"),
                total(L.c.gross_net, self.prev_from, self.prev_to).label("prev_gross_net"),
            ]
        if self.tp:
            in_period = L.c.day.between(self._day(f.date_from), self._day(f.date_to))
            cols += [
                # NULL, not 0, when the period has no known Total TP: "no TP figure" is not "TP figure 0".
                func.sum(case((in_period, L.c.tg_tp))).label("tg_tp"),
                *(
                    total(L.c[name], f.date_from, f.date_to).label(name)
                    for name in ("tp_incompletos", "tp_units", "tp_costo")
                ),
            ]
        if self.sell:
            cols += [total(L.c[name], f.date_from, f.date_to).label(name) for name in grouping.SELL_SUM_COLUMNS]
        if self.cupones:
            cols += [total(L.c[name], f.date_from, f.date_to).label(name) for name in grouping.COUPON_SUM_COLUMNS]
        return select(*cols).group_by(L.c.product, L.c.mla).subquery("agg")

    def _pair_source(self):
        """Every (product, MLA) pair of the universe with its aggregates, its
        last sale ever and its publication/product attributes -- what gets
        materialized once."""
        agg = self._agg()
        # Product 0 ("sin producto": items with no frozen cost row) has no
        # product index to reach its sales through: its sub-rows read only
        # the request's accreditation window, never the whole history (their
        # ageing/last sale looks back over that window only).
        history = self._ranges() if self.product_item_id == NO_PRODUCT else None
        mlas = None if self.mla_set is None else select(self.mla_set.c.mla)
        if self.use_lines:
            last_query = persisted_last_sales(product=self.product_item_id, ranges=history, mlas=mlas)
        else:
            last_query = last_sales(
                sqlite=self.sqlite, product=self.product_item_id, ranges=history, groups=self._touched()
            )
            if mlas is not None:
                # Restricted BEFORE the aggregation: the history of the MLAs outside the set is never read, so a
                # small set costs its own sales, not the whole store's (filtering the aggregate afterwards is what
                # it was).
                last_query = last_query.where(MlOrderItemOps.item_id.in_(mlas))
        last = self._with_fuera_last(last_query).cte("last_sale")
        published = select(M.item_id, M.mlp_publicationID).where(M.item_id.isnot(None), M.mlp_publicationID.isnot(None))
        if self.product_item_id is not None:
            published = published.where(M.item_id == self.product_item_id)
        published = self._in_mla_set(published, M.mlp_publicationID)
        pair_ads = self._pair_ads() if self.ads else None
        # Por fuera alone: only the pairs it sold (the ML publications are not its universe).
        universe = [select(last.c.product, last.c.mla)] + ([] if self.canal == "fuera" else [published])
        if pair_ads is not None and self.ads_unattributed and self.product_item_id in (None, NO_PRODUCT):
            # Ad-only rows: the MLAs no product owns have no sale or publication pair to carry their ads.
            universe.append(select(pair_ads.c.product, pair_ads.c.mla).where(pair_ads.c.product == NO_PRODUCT))
        pairs = union(*universe).subquery("pairs")
        if self.product_item_id is not None:
            pub = self._pub(select(pairs.c.mla))
        else:
            # `None` resolves every publication of the store; with a set, only the set's.
            pub = self._pub(None if self.mla_set is None else select(self.mla_set.c.mla))
        sums = [c for c in agg.c.keys() if c not in ("product", "mla")]
        # With the toggle ON the money columns come out already net of ads; `costo` never changes.
        ads = func.coalesce(pair_ads.c.ads, 0) if pair_ads is not None else None
        prev_ads = func.coalesce(pair_ads.c.prev_ads, 0) if pair_ads is not None else None

        def money(name: str) -> Any:
            # Total TP stays NULL where it is unknown; the ads come off it like off Total Gauss.
            base = agg.c[name] if name == "tg_tp" else func.coalesce(agg.c[name], 0)
            if pair_ads is None or name not in ("tg", "mtg", "prev_tg", "prev_mtg", "tg_tp"):
                return base
            if name.startswith("prev_"):
                return base - prev_ads if self.prev_ads_covered else cast(null(), Numeric(16, 2))
            return base - ads

        # The group view (and opening a node) reads each pair's key and label
        # per tree level as COLUMNS: the levels' small lookup joins run once here.
        dimensions = []
        if self.f.group_by == "group" or self.scope:
            dimensions = [
                grouping.dimension_of(
                    kind,
                    marca=P.marca,
                    categoria=P.categoria,
                    subcategoria_id=P.subcategoria_id,
                    store_id=pub.c.store_id,
                )
                for kind in self.levels[: self.key_levels]
            ]
        source = (
            select(
                pairs.c.product.label("product"),
                pairs.c.mla.label("mla"),
                pub.c.item_id.label("pub_item_id"),
                pub.c.store_id,
                pub.c.status,
                pub.c.listing_type,
                pub.c.listing_kind,
                pub.c.is_catalog,
                pub.c.is_full,
                pub.c.start_day,
                self._pub_title(pub.c.title, last),
                pub.c.thumbnail,
                P.descripcion,
                P.codigo if self.canal == "ml" else func.coalesce(P.codigo, last.c.fuera_codigo).label("codigo"),
                P.marca,
                P.categoria,
                P.subcategoria_id,
                *(money(name).label(name) for name in sums),
                *([ads.label("ads_cost")] if ads is not None else []),
                *(
                    [func.coalesce(pair_ads.c[name], 0).label(name) for name in ADS_PAIR_COLUMNS]
                    if pair_ads is not None
                    else []
                ),
                last.c.last_at,
                business_date(last.c.last_at, self.sqlite).label("last_day"),
                *(
                    sql_column
                    for level, dimension in enumerate(dimensions)
                    for sql_column in (
                        dimension.key.label(grouping.key_column(level)),
                        dimension.label.label(grouping.label_column(level)),
                    )
                ),
            )
            .select_from(pairs)
            .outerjoin(pub, pub.c.mla == pairs.c.mla)
            .outerjoin(P, P.item_id == pairs.c.product)
            .outerjoin(agg, and_(agg.c.product == pairs.c.product, agg.c.mla == pairs.c.mla))
            .outerjoin(last, and_(last.c.product == pairs.c.product, last.c.mla == pairs.c.mla))
        )
        if pair_ads is not None:
            source = source.outerjoin(
                pair_ads, and_(pair_ads.c.product == pairs.c.product, pair_ads.c.mla == pairs.c.mla)
            )
        if self.scope_pairs is not None:
            # Fail closed: an empty scope matches nothing, and a pair with no
            # product (NULL marca/categoría) never matches a scoped caller.
            en_marcas = (
                tuple_(func.upper(P.marca), func.upper(P.categoria)).in_(self.scope_pairs)
                if self.scope_pairs
                else false()
            )
            # The brand scope is ML's (owner 09/12: "los vendedores no debería necesitar el permiso de marca para ver
            # métricas por fuera"): the fuera pairs are bounded by their seller scope (`fuera_scope`), never by brand.
            source = source.where(en_marcas if self.canal == "ml" else or_(pairs.c.mla == fuera.FUERA_MLA, en_marcas))
        if self.f.audit is not None:
            source = source.where(*self._audit_conditions(self.f.audit, pairs))
        for dimension in dimensions:
            for target, onclause in dimension.joins:
                source = source.outerjoin(target, onclause)
        return source

    def _audit_conditions(self, scope: AuditScope, pairs: Any) -> List[Any]:
        """The pairs `scope` keeps: its products on every pair, the promotions on the ML ones, the publication filters'
        products on the fuera ones."""
        es_fuera = pairs.c.mla == fuera.FUERA_MLA
        conditions = []
        if scope.products is not None:
            conditions.append(self._within(pairs.c.product, scope.products, Integer))
        if scope.con_promo is not None:
            conditions.append(or_(es_fuera, self._within(pairs.c.mla, scope.con_promo, String)))
        if scope.sin_promo:
            conditions.append(or_(es_fuera, not_(self._within(pairs.c.mla, scope.sin_promo, String))))
        if scope.fuera_products is not None:
            conditions.append(or_(~es_fuera, self._within(pairs.c.product, scope.fuera_products, Integer)))
        return conditions

    def _within(self, column: Any, values: FrozenSet[Any], type_: Any) -> Any:
        """`column` is one of `values`, which can be thousands: one array parameter read as a hashed subquery on
        Postgres (a negated `ANY(array)` is only hashed from version 15 on), a plain IN on SQLite."""
        if not values:
            return false()
        if self.sqlite:
            return column.in_(sorted(values))
        return column.in_(select(func.unnest(literal(sorted(values), ARRAY(type_)))))

    def _with_fuera_last(self, ml_last: Any) -> Any:
        """The last sale of every pair the canal reads: ML's (`ml_last`, unchanged for "ml"), the fuera pairs'
        (`fuera.fuera_last_sales`, with what names a "sin producto" row) or both."""
        if self.canal == "ml":
            return ml_last
        fuera_last = fuera.fuera_last_sales(self.fuera_scope, sqlite=self.sqlite, product=self.product_item_id)
        if self.canal == "fuera":
            return fuera_last
        ml = ml_last.subquery("ml_last_sale")
        text_null = cast(null(), String)
        return union_all(
            select(
                ml.c.product, ml.c.mla, ml.c.last_at, text_null.label("fuera_title"), text_null.label("fuera_codigo")
            ),
            fuera_last,
        )

    def _pub_title(self, pub_title: Any, last: Any) -> Any:
        """The pair's `pub_title`: its publication's title; a fuera pair has none and takes its article text (the
        title of a "sin producto" row, and what the search reads on it, S5)."""
        if self.canal == "ml":
            return pub_title.label("pub_title")
        return func.coalesce(pub_title, last.c.fuera_title).label("pub_title")

    # ── request lifecycle: the lines and the pair aggregate, computed ONCE ──

    def _materialize(
        self,
        name: str,
        source: Any,
        types: Optional[Dict[str, Any]] = None,
        analyze: Sequence[str] = (),
    ) -> Any:
        self.db.execute(CreateTempTableAs(name, source))
        if not self.sqlite:
            # A fresh temp table has no statistics: without them the planner
            # guesses tiny row counts and nests loops over it (seen: 0.7 s
            # for one chip count). `analyze` names the columns the statements
            # filter, join or group on: the statistics of the wide display
            # columns (titles, thumbnails, sums) are never read and were most
            # of the ANALYZE (measured: 255 ms for 25.000 pairs, ~50 ms now).
            have = source.selected_columns.keys()
            columns = [c for c in analyze if c in have]
            self.db.execute(text(f"ANALYZE {name}" + (f" ({', '.join(columns)})" if columns else "")))
        types = types or {}
        return table(name, *(column(c, types.get(c)) for c in source.selected_columns.keys()))

    def _in_ads_period(self, day_column: Any, start: date, end: date) -> Any:
        return day_column.between(self._day(start), self._day(end))

    def _load_comparison_coverage(self) -> None:
        """Whether EVERY advertiser has a closed (or mismatch) ledger row for EVERY day of the comparison
        period: otherwise its ads are unknown there and the previous-period values must be NULL. One statement
        for the Product Ads (`prev_ads_covered`) and, in position 2, Display and Brand Ads
        (`prev_account_covered`: a source the ledger never saw is unknown too)."""
        days = (self.prev_to - self.prev_from).days + 1
        covered = case(
            (
                and_(
                    MlAdsDayLedger.status.in_(ADS_COVERED),
                    self._in_ads_period(MlAdsDayLedger.day, self.prev_from, self.prev_to),
                ),
                1,
            ),
            else_=0,
        )
        sources = (ADS_SOURCE, *ACCOUNT_SOURCES) if self.ads_all else (ADS_SOURCE,)
        counts: Dict[str, List[int]] = {}
        for source, n in self.db.execute(
            select(MlAdsDayLedger.source, func.sum(covered))
            .where(MlAdsDayLedger.source.in_(sources))
            .group_by(MlAdsDayLedger.source, MlAdsDayLedger.advertiser_id)
        ):
            counts.setdefault(source, []).append(int(n or 0))

        def whole(source: str) -> bool:
            return bool(counts.get(source)) and all(n == days for n in counts[source])

        self.prev_ads_covered = whole(ADS_SOURCE)
        self.prev_account_covered = all(whole(source) for source in ACCOUNT_SOURCES)

    def _account_level(self) -> AccountLevel:
        """Display (net of its brand contributions and through the single IVA function) and Brand Ads (stored cost,
        basis never measured) of the period and the comparison period: ONE statement over both account-level tables
        and the Display contributions (`_display_contribution_share`), so the request keeps its statement count."""
        D, B = MlAdsDisplayCampaignDay, MlAdsBrandDay

        def parts(day: Any, amount: Any, label: str, base: Any = None):
            def within(start: date, end: date) -> Any:
                return func.coalesce(func.sum(case((self._in_ads_period(day, start, end), amount), else_=0)), 0)

            query = select(
                literal(label).label("kind"),
                within(self.f.date_from, self.f.date_to).label("now"),
                within(self.prev_from, self.prev_to).label("before"),
            )
            if base is not None:
                query = query.select_from(base)
            return query.where(
                or_(
                    self._in_ads_period(day, self.f.date_from, self.f.date_to),
                    self._in_ads_period(day, self.prev_from, self.prev_to),
                )
            )

        share, covered_rows = self._display_contribution_share()
        found = {
            kind: (Decimal(str(now)), Decimal(str(before)))
            for kind, now, before in self.db.execute(
                union_all(
                    parts(D.day, D.consumed_budget, "display"),
                    parts(B.day, B.cost, "brand"),
                    parts(D.day, share, "display_contribution", covered_rows),
                )
            )
        }
        display, prev_display = found.get("display", (Decimal(0), Decimal(0)))
        # Brand Ads' cost was measured on 2026-10-08 (Engram #2307) and is all zero, so there is no IVA basis to
        # apply (`ads_cost_net_of_iva` refuses "brand_ads"): it is subtracted as stored (owner decision, #2720).
        brand, prev_brand = found.get("brand", (Decimal(0), Decimal(0)))
        covered, prev_covered = found.get("display_contribution", (Decimal(0), Decimal(0)))
        return AccountLevel(
            display_api=display,
            display_net=ads_cost_net_of_iva(display - covered, "display"),
            brand=brand,
            prev_display_net=ads_cost_net_of_iva(prev_display - prev_covered, "display"),
            prev_brand=prev_brand,
            display_contribution=covered,
            prev_display_contribution=prev_covered,
        )

    def _display_contribution_share(self) -> Tuple[Any, Any]:
        """What the Display brand contributions cover of each Display day row (ml-ads-display-contributions S2), as
        `(share, rows)`: the share expression and the day rows joined to the contribution each one meets.

        `_ads_source`'s rule over the Display day rows, and the same as `contributions.display_contributions` (the
        Display tab): a Display contribution matches its advertiser's rows in its range, of its campaign or, with no
        campaign, of every campaign. `percentage` covers p% of the row; `fixed_amount` spreads its counted amount
        (`full`: all of it; `refund_difference`: at most the range's spend) by the row's share of the WHOLE range's
        Display spend; a range that spent nothing has nothing to spread over. The write API keeps a row from meeting
        two contributions (no overlap per campaign, nor between a whole-account range and a campaign one)."""
        D, C = MlAdsDisplayCampaignDay, MlAdsCampaignContribution

        def touches(start: date, end: date) -> Any:
            return and_(C.date_from <= self._day(end), C.date_to >= self._day(start))

        meets = and_(
            C.channel == "display",
            C.deleted_at.is_(None),  # a soft-deleted contribution covers nothing (ml-ads-aportes-robust S6)
            D.advertiser_id == C.advertiser_id,
            or_(C.campaign_id.is_(None), D.campaign_id == C.campaign_id),
            D.day.between(C.date_from, C.date_to),
        )
        spend = (
            select(C.id.label("id"), func.sum(D.consumed_budget).label("spend"))
            .select_from(C)
            .join(D, meets)
            .where(
                C.kind == "fixed_amount",
                or_(touches(self.f.date_from, self.f.date_to), touches(self.prev_from, self.prev_to)),
            )
            .group_by(C.id)
            .cte("display_contribution_spend")
        )
        counted = case((C.settlement == "full", C.value), (C.value < spend.c.spend, C.value), else_=spend.c.spend)
        # `1.0` keeps SQLite (the unit tests) off integer division; Postgres reads it as numeric.
        share = case(
            (C.kind == "percentage", D.consumed_budget * C.value / literal_column("100.0")),
            (spend.c.spend > 0, D.consumed_budget * literal_column("1.0") * counted / spend.c.spend),
            else_=0,
        )
        return share, D.__table__.join(C, meets).outerjoin(spend, spend.c.id == C.id)

    def _ads_source(self) -> Any:
        """Product Ads cost per (MLA, ad day) over the period and its comparison, summed over ad groups, with the
        brand contributions that cover part of it (ml-ads-brand-contribution S5, S6, S9), computed per item row, and
        the cost of its item rows with no campaign (`no_campaign`, ml-ads-aportes-robust S8).

        An item row belongs to a Product Ads contribution by its own (`advertiser_id`, `campaign_id`, `day`); no
        campaign (NULL or 0) never does, nor does a Display contribution whose campaign id equals the row's. A
        campaign's ranges never overlap (the write API rejects it under the campaign row lock), so a row meets at most
        one.
        `percentage` covers p% of the row; `fixed_amount` spreads its counted amount (`full`: all of it;
        `refund_difference`: at most the range's spend) by the row's share of the WHOLE range's spend, which may
        reach past the request's days; a range that spent nothing has nothing to spread over."""
        I, C = MlAdsItemDay, MlAdsCampaignContribution
        day = I.day

        def touches(start: date, end: date) -> Any:
            return and_(C.date_from <= self._day(end), C.date_to >= self._day(start))

        in_range = and_(
            C.channel == "product_ads",
            C.deleted_at.is_(None),  # a soft-deleted contribution covers nothing (ml-ads-aportes-robust S6)
            I.advertiser_id == C.advertiser_id,
            I.campaign_id == C.campaign_id,
            day.between(C.date_from, C.date_to),
        )
        spend = (
            select(C.id.label("id"), func.sum(I.cost).label("spend"))
            .select_from(C)
            .join(I, in_range)
            .where(
                C.kind == "fixed_amount",
                or_(touches(self.f.date_from, self.f.date_to), touches(self.prev_from, self.prev_to)),
            )
            .group_by(C.id)
            .cte("ads_contribution_spend")
        )
        counted = case((C.settlement == "full", C.value), (C.value < spend.c.spend, C.value), else_=spend.c.spend)
        # `1.0` keeps SQLite (the unit tests) off integer division; Postgres reads it as numeric.
        share = case(
            (C.kind == "percentage", I.cost * C.value / literal_column("100.0")),
            (spend.c.spend > 0, I.cost * literal_column("1.0") * counted / spend.c.spend),
            else_=0,
        )
        no_campaign = item_day_without_campaign(I)
        query = (
            select(
                I.item_id.label("mla"),
                day.label("day"),
                func.sum(I.cost).label("cost"),
                func.sum(share).label("contribution"),
                func.sum(case((no_campaign, I.cost), else_=0)).label("no_campaign"),
                *(func.sum(getattr(I, name)).label(name) for name in ADS_METRICS),
            )
            .select_from(I)
            .outerjoin(C, and_(in_range, ~no_campaign))
            .outerjoin(spend, spend.c.id == C.id)
            .where(
                or_(
                    self._in_ads_period(day, self.f.date_from, self.f.date_to),
                    self._in_ads_period(day, self.prev_from, self.prev_to),
                )
            )
            .group_by(I.item_id, day)
        )
        return self._in_mla_set(query, I.item_id)

    def _pair_ads(self) -> Any:
        """Per OWNER pair (owner product, MLA), its ads of the period and of the comparison period, NET of IVA.
        An MLA's ads land on ONE pair (`ads_owner_select`). Ads owned by nobody (`NO_PRODUCT`) are kept only in
        the unfiltered view: under a filter or a PM scope they belong to no row and subtract from none (MA-5)."""
        A = self.ads_lines
        owner = ads_owner_select(sqlite=self.sqlite, mlas=select(A.c.mla)).subquery("ads_owner")
        in_period = self._in_ads_period(A.c.day, self.f.date_from, self.f.date_to)
        current = case((in_period, A.c.cost), else_=0)
        contribution = case((in_period, A.c.contribution), else_=0)
        # What the board subtracts: the cost net of the brand contributions (S9); `ads_cost_api` stays ML's gross.
        net = A.c.cost - A.c.contribution
        previous = case((self._in_ads_period(A.c.day, self.prev_from, self.prev_to), net), else_=0)
        query = (
            select(
                owner.c.owner_product.label("product"),
                A.c.mla.label("mla"),
                ads_cost_net_of_iva(func.sum(current - contribution), ADS_SOURCE).label("ads"),
                ads_cost_net_of_iva(func.sum(previous), ADS_SOURCE).label("prev_ads"),
                func.sum(current).label("ads_cost_api"),
                func.sum(contribution).label("ads_contribution"),
                func.sum(case((in_period, A.c.no_campaign), else_=0)).label("ads_no_campaign"),
                *(func.sum(case((in_period, A.c[name]), else_=0)).label(f"ads_{name}") for name in ADS_METRICS),
            )
            .select_from(A.join(owner, owner.c.mla == A.c.mla))
            .group_by(owner.c.owner_product, A.c.mla)
        )
        if not self.ads_unattributed:
            query = query.where(owner.c.owner_product != NO_PRODUCT)
        # Read twice (the ad-only pairs and the join): computed once.
        return query.cte("pair_ads").prefix_with("MATERIALIZED", dialect="postgresql")

    def _pair_stats(self) -> Tuple[str, ...]:
        """The pair table's columns worth statistics: the fixed ones plus the
        group view's key columns (a node is opened by equality on them)."""
        return PAIR_STATS + tuple(grouping.key_column(level) for level in range(self.key_levels))

    def __enter__(self) -> "Board":
        # Everything below runs in ONE transaction: a SAVEPOINT inside the
        # request's transaction, rolled back on the way out whatever happens.
        self._savepoint = self.db.begin_nested()
        if not self.db.in_transaction() or not self._savepoint.is_active:
            raise RuntimeError("Board needs an open transaction: its temp tables must not outlive it")
        if self.f.mla_source is not None:
            # First: the lines and the pairs read it. Same savepoint, so it is
            # rolled back with them and never reaches another pooled client.
            self.mla_set = self._materialize(MLA_SET_TABLE, mla_set_query(self.f.mla_source), analyze=("mla",))
        if self.canal != "ml":
            source = fuera.documents()
            types = {c.name: c.type for c in source.selected_columns}
            documents = self._materialize(FUERA_TABLE, source, types, analyze=("fecha", "product"))
            self.fuera_scope = replace(self.fuera_scope, documentos=documents)
        # The persisted lines are independent rows: the pair filters bound the read, no lookups needed.
        predicates = None if self.use_lines else self._line_predicates()
        if predicates is not None:
            self.touched = self._materialize(TOUCHED_TABLE, groups_touching(predicates), analyze=("group_key",))
        self.lines = self._materialize(LINES_TABLE, self._lines_source(), {"day": Date()}, LINES_STATS)
        if self.ads:
            self._load_comparison_coverage()
            if self.ads_unattributed:
                self.account = self._account_level()
            self.ads_lines = self._materialize(ADS_TABLE, self._ads_source(), {"day": Date()}, ("mla", "day"))
        self.t = self._materialize(PAIRS_TABLE, self._pair_source(), analyze=self._pair_stats())
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if not self._savepoint.is_active:
            # Someone committed (or rolled back) the transaction in the middle
            # of the board: under transaction pooling the rest may have run on
            # another server connection. A bug, never a state to paper over.
            if exc_type is None:
                raise RuntimeError("The board's transaction ended midway (commit/rollback inside Board)")
            return
        # Read-only: roll back. The CREATE goes with it -- nothing survives,
        # and a failed statement's aborted transaction is usable again, so the
        # caller sees the ORIGINAL error, not a cleanup one.
        self._savepoint.rollback()

    @property
    def _in_scope(self) -> bool:
        """Reading the pairs of ONE node (see `__init__`), not the whole board."""
        return bool(self.scope) and not self._unscoped_depth

    def _has_row_filters(self) -> bool:
        """Whether any ROW filter is active: derived from `ROW_AXES` (each axis
        and its `_exclude` twin) so a new row filter cannot be forgotten."""
        f = self.f
        return bool(
            f.solo_con_ventas or any(getattr(f, axis) or getattr(f, f"{axis}_exclude", ()) for axis in ROW_AXES)
        )

    def _survivors(self) -> Any:
        """The keys of the product rows that pass EVERY filter as whole
        products (a MATERIALIZED CTE: the planner reads its true size) -- built
        UNSCOPED, or it would ask for itself. ONE CTE object per board: the
        statements that filter pairs twice (the pairs and their keys) must
        share it, or SQL would see two CTEs with one name."""
        if self._survivors_cte is None:
            self._unscoped_depth += 1
            try:
                rows = self.rows()
            finally:
                self._unscoped_depth -= 1
            self._survivors_cte = (
                select(rows.c.rk, rows.c.product).cte("scope_keys").prefix_with("MATERIALIZED", dialect="postgresql")
            )
        return self._survivors_cte

    def _is_survivor(self, pairs: Any, rk: Any) -> Any:
        """Whether a pair belongs to a product that passes every row filter.
        On Postgres: `product = ANY(<array of the survivors>)`, the array built
        ONCE by an InitPlan and probed as a hash. A semi-join against the CTE
        is the natural spelling, but the planner cannot size a CTE filtered on
        aggregates (it guesses ONE row), nests loops over the pair table and
        scans it once per survivor (measured: 2.2 s per statement on 1.000
        survivors; this form: milliseconds)."""
        survivors = self._survivors()
        if self.sqlite:
            return rk.in_(select(survivors.c.rk))
        return pairs.c.product == any_(func.array(select(survivors.c.product).scalar_subquery()))

    def filtered_pairs(self, skip: str = ""):
        """One row per (product, MLA) pair that passes every filter but
        `skip` (one of `PAIR_AXES`, or "" for none), read from the request's
        materialized pair table."""
        if skip and skip not in PAIR_AXES:
            raise ValueError(f"Not a pair axis: {skip!r} (expected one of {PAIR_AXES})")
        f, t = self.f, self.t
        rk = t.c.mla if self.by_pub else cast(t.c.product, String)
        q = select(
            rk.label("rk"),
            *(t.c[name] for name in t.c.keys()),
            func.coalesce(t.c.descripcion, t.c.pub_title).label("title"),
        )
        conditions = []
        if f.stores and skip != "stores":
            ids = [int(s) for s in f.stores if s != NO_STORE]
            store_match = [t.c.store_id.in_(ids)] if ids else []
            if NO_STORE in f.stores:
                store_match.append(t.c.store_id.is_(None))
            conditions.append(self._ml_only_condition(t, or_(*store_match)))
        if f.pub_status and skip != "pub_status":
            conditions.append(self._ml_only_condition(t, t.c.status.in_(f.pub_status)))
        if f.pub_type and skip != "pub_type":
            types = []
            listing = [x for x in f.pub_type if x in ("clasica", "premium")]
            if listing:
                types.append(t.c.listing_type.in_(listing))
            if "catalogo" in f.pub_type:
                types.append(t.c.is_catalog == True)  # noqa: E712 -- untyped temp-table column
            if "full" in f.pub_type:
                types.append(t.c.is_full == True)  # noqa: E712
            conditions.append(self._ml_only_condition(t, or_(*types)))
        if f.pub_status_exclude and skip != "pub_status":
            # A pair with no known status is not "paused": keep it. (A fuera pair has none: always kept.)
            conditions.append(or_(t.c.status.is_(None), t.c.status.notin_(f.pub_status_exclude)))
        if f.pub_type_exclude and skip != "pub_type":
            hidden = [x for x in f.pub_type_exclude if x in ("clasica", "premium")]
            if hidden:
                conditions.append(or_(t.c.listing_type.is_(None), t.c.listing_type.notin_(hidden)))
            if "catalogo" in f.pub_type_exclude:
                conditions.append(t.c.is_catalog.isnot(True))
            if "full" in f.pub_type_exclude:
                conditions.append(t.c.is_full.isnot(True))
        if f.marcas and skip != PRODUCT_AXIS:
            conditions.append(func.upper(t.c.marca).in_([m.upper() for m in f.marcas]))
        if f.categorias and skip != PRODUCT_AXIS:
            conditions.append(func.upper(t.c.categoria).in_([c.upper() for c in f.categorias]))
        if f.subcategorias and skip != PRODUCT_AXIS:
            conditions.append(t.c.subcategoria_id.in_(f.subcategorias))
        if self.pm_pairs is not None and skip != PRODUCT_AXIS:
            conditions.append(
                or_(
                    *(
                        and_(func.upper(t.c.marca) == marca, func.upper(t.c.categoria) == categoria)
                        for marca, categoria in self.pm_pairs
                    )
                )
                if self.pm_pairs
                else false()
            )
        if f.q is not None:
            # Publicaciones ML's search (`search_parts`) on the pair: its MLA, its title and SKUs, and its product.
            fields = SearchFields(
                item_id=t.c.mla, title=t.c.pub_title, skus=item_skus(t.c.mla), item_in=self._mla_in(t.c.mla)
            )
            conditions.append(or_(*search_parts(f.q, t.c, fields)))
        if self.product_item_id is not None:
            conditions.append(t.c.product == self.product_item_id)
        if self._in_scope:
            conditions.extend(t.c[grouping.key_column(level)] == key for level, key in enumerate(self.scope))
            if self._has_row_filters():
                conditions.append(self._is_survivor(t, rk))
        if conditions:
            q = q.where(*conditions)
        return q.subquery("fp")

    def _row_axis(self, bucket: Any, include: Tuple[str, ...], exclude: Tuple[str, ...]) -> List[Any]:
        """A row chip group's conditions on its (never NULL) bucket column."""
        conditions = []
        if include:
            conditions.append(bucket.in_(include))
        if exclude:
            conditions.append(bucket.notin_(exclude))
        return conditions

    def _stock_axis(self, c: Any) -> List[Any]:
        """The Stock chips' conditions on a summed row: its ERP bucket, or its product being one of `stocked`."""
        f = self.f

        def any_of(chosen: Tuple[str, ...]) -> Any:
            buckets = tuple(name for name in chosen if name != STOCK_ANYWHERE)
            found = [c.stock_bucket.in_(buckets)] if buckets else []
            if STOCK_ANYWHERE in chosen:
                found.append(self._within(c.product, f.stocked, Integer))
            return or_(*found)

        if STOCK_ANYWHERE not in (*f.stock, *f.stock_exclude):
            return self._row_axis(c.stock_bucket, f.stock, f.stock_exclude)
        if f.stocked is None:
            raise ValueError("stock=anywhere needs the products with stock (fail closed: never every product)")
        return [
            *([any_of(f.stock)] if f.stock else []),
            *([not_(any_of(f.stock_exclude))] if f.stock_exclude else []),
        ]

    def _axis_active(self, axis: str) -> bool:
        """Whether the filter has anything on pair axis `axis`: an unfiltered
        axis changes nothing when it is cleared."""
        f = self.f
        if axis == "stores":
            return bool(f.stores)
        if axis == "pub_status":
            return bool(f.pub_status or f.pub_status_exclude)
        if axis == "pub_type":
            return bool(f.pub_type or f.pub_type_exclude)
        if axis == PRODUCT_AXIS:
            return bool(f.marcas or f.categorias or f.subcategorias or self.pm_pairs is not None)
        return False

    def _row_aggregate(self, skip: str):
        """The board's rows BEFORE any row filter: one row per product (or
        MLA) of the pairs that pass every pair filter but `skip`, with its
        derived markup, ageing day, alert flags, stock and buckets."""
        fp = self.filtered_pairs(skip)
        product = fp.c.product if not self.by_pub else fp.c.pub_item_id
        g = (
            select(
                fp.c.rk,
                (
                    func.max(fp.c.product)
                    if not self.by_pub
                    else func.coalesce(func.max(product), func.max(fp.c.product))
                ).label("product"),
                func.max(fp.c.title).label("title"),
                self._publications_count(fp.c.mla).label("pubs"),
                *(
                    func.sum(fp.c[name]).label(name)
                    for name in (
                        "units",
                        "gross",
                        "tg",
                        "mtg",
                        "costo",
                        "prev_units",
                        "prev_gross",
                        "prev_tg",
                        "prev_mtg",
                        "prev_costo",
                        "w3d",
                        "w7d",
                        "w15d",
                        "w30d",
                        "u24",
                        *(("ads_cost", "ads_cost_api") if self.ads else ()),
                        *(grouping.TP_SUM_COLUMNS if self.tp else ()),
                        *(grouping.SELL_SUM_COLUMNS if self.sell else ()),
                        *(grouping.COUPON_SUM_COLUMNS if self.cupones else ()),
                        *(grouping.NET_SUM_COLUMNS if self.net else ()),
                    )
                ),
                func.max(fp.c.last_day).label("last_day"),
                func.max(fp.c.last_at).label("last_at"),
                func.min(fp.c.start_day).label("start_day"),
                # A publication row's kind rank (a product row: its best publication's), for `listing_kind`.
                func.min(listing_rank(fp.c.listing_kind)).label("listing_rank"),
                *self._canal_columns(fp),
                *self._shipping_cost(fp),
            )
            .group_by(fp.c.rk)
            .subquery("g")
        )
        markup = case((g.c.costo > 0, g.c.mtg * 100 / g.c.costo), else_=None)
        markup_prev = case((g.c.prev_costo > 0, g.c.prev_mtg * 100 / g.c.prev_costo), else_=None)
        delta = markup - markup_prev
        ref_day = func.coalesce(g.c.last_day, g.c.start_day)
        sin_ventas = g.c.w30d == 0
        # ONE ageing bucketing for the chips, the KPI bar and the alert.
        ageing_bucket = case(
            (ref_day >= self._day(self.today - timedelta(days=AGEING_OK_DAYS)), literal("up_to_30")),
            (ref_day >= self._day(self.today - timedelta(days=AGEING_ALERT_DAYS)), literal("from_31_to_60")),
            (ref_day.isnot(None), literal("over_60")),
            else_=literal(AGEING_NO_REFERENCE),
        )
        ageing_60 = ageing_bucket == "over_60"
        cayendo = delta <= FALLING_MARGIN_PP
        # The row's stock: ONE join by primary key on the row's product inside
        # this statement, never a lookup per row. Product 0 ("sin producto")
        # and products missing from the ERP mirror have none: "sin dato".
        erp = P.__table__.alias("row_stock")
        stock = erp.c.stock
        stock_bucket = case(
            (stock.is_(None), literal("sin_dato")),
            (stock > 0, literal("con_stock")),
            else_=literal("sin_stock"),
        )
        q = select(
            *g.c,
            markup.label("markup"),
            markup_prev.label("markup_prev"),
            delta.label("markup_delta"),
            ref_day.label("ref_day"),
            case((sin_ventas, 1), else_=0).label("a_sin_ventas_30d"),
            case((ageing_60, 1), else_=0).label("a_ageing_60d"),
            case((cayendo, 1), else_=0).label("a_margen_cayendo"),
            # A "sin producto" fuera row is keyed by a negative product id (`fuera`).
            *([case((g.c.product < 0, 1), else_=0).label("a_sin_producto")] if self.canal != "ml" else []),
            *([case((g.c.tp_incompletos > 0, 1), else_=0).label(f"a_{SIN_COSTO_ALERT}")] if self.tp else []),
            stock.label("stock"),
            stock_bucket.label("stock_bucket"),
            ageing_bucket.label("ageing_bucket"),
            *self._sell_sort_columns(g),
        ).select_from(g.outerjoin(erp, erp.c.item_id == g.c.product))
        return q

    def _sell_sort_columns(self, g: Any) -> List[Any]:
        """The sell out sort keys of a summed row (`ConSo` in SQL, Costo SI T3 D1): NULL wherever the screen shows an
        empty cell, so those rows sort last both ways instead of as 0 among the real figures. `markup_sell` is
        `so.markup_con_so(limpio, m_sell_out, costo)` written in SQL, `limpio` = `mtg + costo` (one formula; a test
        pins `Row.markup_sell` against this order). No sell in: the frozen cost is costo SI."""
        if not self.sell:
            return []
        applies = g.c.sell_out_lineas > 0
        columns = [
            case((applies, g.c.sell_out), else_=None).label("sell_out_sort"),
            case((applies, g.c.tg + g.c.sell_out), else_=None).label("total_gauss_sell"),
        ]
        limpio, costo = g.c.mtg + g.c.costo, g.c.costo
        columns.append(
            case((and_(applies, costo != 0), (limpio + g.c.m_sell_out - costo) * 100 / costo), else_=None).label(
                "markup_sell"
            )
        )
        if not self.cupones:
            return columns
        # `ConCupones` in SQL: Total Gauss plus the sell out and the aportes, and the markup with both.
        columns.append((g.c.tg + g.c.sell_out + g.c.cupon_aportes).label("total_gauss_cupones"))
        columns.append(
            case(
                (costo != 0, (g.c.mtg + g.c.m_sell_out + g.c.m_cupon_aportes) * 100 / costo),
                else_=None,
            ).label("markup_cupones")
        )
        return columns

    def _has_activity(self, c: Any) -> Any:
        """The "solo con ventas" predicate on a summed row: a sale in the period, or (toggle ON) ads in it, or a
        shipping cost (`_shipping_cost`).
        Ads by ML's GROSS spend: a brand contribution can take the net cost to zero or below, and that row must stay
        (its contribution is in Total Gauss and in the KPI Ads block alike)."""
        activity = [c.units > 0]
        if self.ads:
            activity.append(c.ads_cost_api > 0)
        if self.canal != "ml":
            activity.append(c.shipping_cost != 0)
        return or_(*activity) if len(activity) > 1 else activity[0]

    def _shipping_cost(self, pairs: Any) -> List[Any]:
        """The summed cost of the shipping items (`ventas.ENVIOS`), for `_has_activity`: the shipment tied to a venta
        por fuera (`fuera._envios_vinculados`) has a cost and no unit, and its row must stay or Total Gauss would not
        subtract it. None with ML alone, whose statements stay as they are."""
        if self.canal == "ml":
            return []
        return [func.sum(case((pairs.c.product.in_(ENVIOS), pairs.c.costo), else_=0)).label("shipping_cost")]

    def _next_table(self, prefix: str) -> str:
        self._table_seq += 1
        return f"{prefix}_{self._table_seq}"

    def _row_table(self, skip: str) -> Any:
        """`_row_aggregate(skip)` materialized ONCE per request (and per distinct
        way of reading the pairs): the KPIs, every chip count, the page and the
        group views all filter and sum these few thousand rows instead of
        re-aggregating the whole pair table in each statement (measured: 11
        aggregations of 25.000 pairs per board request). Clearing an axis that
        has no filter is the very same read, so it shares the table."""
        key = (skip, self._in_scope)
        if key not in self._row_tables:
            # Named BEFORE building the source: the source may materialize
            # another table itself (the group view's survivors are rows too).
            name = self._next_table("board_rows")
            self._row_tables[key] = self._materialize(name, self._row_aggregate(skip), analyze=ROWS_STATS)
        return self._row_tables[key]

    def rows(self, skip_pair_axis: str = "", skip_row_axes: Tuple[str, ...] = (), apply_alerts: bool = True):
        """One row per board row (product or MLA), with the derived markup,
        ageing reference day, alert flags and stock, filtered by the pair
        filters but `skip_pair_axis` (one of `PAIR_AXES`) and the row filters
        (alerts, stock, ageing, "solo con ventas") but `skip_row_axes` (any of
        `ROW_AXES`). An unknown or misplaced axis name raises. A subquery:
        callers page, count or aggregate it."""
        unknown = [axis for axis in skip_row_axes if axis not in ROW_AXES]
        if unknown:
            raise ValueError(f"Not row axes: {unknown} (expected any of {ROW_AXES})")
        if skip_pair_axis and skip_pair_axis not in PAIR_AXES:
            raise ValueError(f"Not a pair axis: {skip_pair_axis!r} (expected one of {PAIR_AXES})")
        skips = set(skip_row_axes)
        T = self._row_table(skip_pair_axis if self._axis_active(skip_pair_axis) else "")
        q = select(*T.c)
        if self._in_scope:
            # The node's pairs are already those of the products that passed
            # every row filter AS WHOLE products: filtering again on the
            # group's own partial sums would drop products the group counted.
            return q.subquery("board_rows")
        if "stock" not in skips:
            q = q.where(*self._stock_axis(T.c))
        if "ageing" not in skips:
            q = q.where(*self._row_axis(T.c.ageing_bucket, self.f.ageing, self.f.ageing_exclude))
        if apply_alerts and self.f.alerts and "alerts" not in skips:
            by_name = {
                "sin_ventas_30d": T.c.a_sin_ventas_30d == 1,
                "ageing_60d": T.c.a_ageing_60d == 1,
                "margen_cayendo": T.c.a_margen_cayendo == 1,
                # By publication only ML lines are read: no row is "sin producto" there.
                SIN_PRODUCTO_ALERT: T.c.a_sin_producto == 1 if self.canal != "ml" else false(),
                SIN_COSTO_ALERT: T.c[f"a_{SIN_COSTO_ALERT}"] == 1 if self.tp else false(),
            }
            q = q.where(or_(*(by_name[a] for a in self.f.alerts)))
        if self.f.solo_con_ventas:
            # On the aggregated ROW, never on its pairs: a product sold today
            # keeps the 30-day sales of its other publications.
            q = q.where(self._has_activity(T.c))
        return q.subquery("board_rows")

    # ── statements ──

    def _ordered(self, rows: Any) -> Any:
        """The board's ORDER BY; with `kind_first` (a product's publication sub-rows), the listing kind rank
        before it, unless the requested sort is the kind itself (its direction then holds)."""
        rank = rows.c.get("listing_rank")
        if self.kind_first and rank is not None and self.f.sort != "listing_kind":
            return (rank.asc(), *self._requested_order(rows))
        return self._requested_order(rows)

    def _requested_order(self, rows: Any) -> Any:
        """The requested sort, then the unique row key.
        The key closes EVERY ordering: rows tie freely (gross 0, units 0...),
        and without a unique last term Postgres may order the ties
        differently in two LIMIT/OFFSET statements -- pages would repeat or
        skip rows."""
        sort_cols = {
            "gross": rows.c.gross,
            "units": rows.c.units,
            "units_24h": rows.c.u24,
            "units_3d": rows.c.w3d,
            "units_7d": rows.c.w7d,
            "units_15d": rows.c.w15d,
            "units_30d": rows.c.w30d,
            "total_gauss": rows.c.tg,
            "markup": rows.c.markup,
            "markup_delta": rows.c.markup_delta,
            "ads_cost": rows.c.ads_cost if self.ads else None,
            "last_sale": rows.c.last_day,
            # More days of ageing = an OLDER reference day.
            "ageing": rows.c.ref_day,
            "title": func.lower(func.coalesce(rows.c.title, "")),
            # Unknown stock ("sin dato") goes last either way, like any NULL.
            "stock": rows.c.stock,
            # An unknown Total TP (incomplete, or no TP-store sale) is NULL: last either way.
            "total_tp": rows.c.tg_tp if self.tp else None,
            "sell_out": rows.c.sell_out_sort if self.sell else None,
            "total_gauss_sell": rows.c.total_gauss_sell if self.sell else None,
            "markup_sell": rows.c.markup_sell if self.sell else None,
            "total_gauss_cupones": rows.c.total_gauss_cupones if self.cupones else None,
            "markup_cupones": rows.c.markup_cupones if self.cupones else None,
            "gross_sin_iva": rows.c.gross_net if self.net else None,
            "operations": rows.c.get("operations"),
        }
        if self.f.sort == "operations" and sort_cols["operations"] is None:
            # The router answers 422 first; never a silent fallback to another order.
            raise ValueError("sort=operations is a group view sort: only its nodes count operations")
        if self.f.sort == "gross_sin_iva" and not self.net:
            # The router answers 422 first; never a silent fallback to another order.
            raise ValueError("sort=gross_sin_iva needs canal=fuera: only the PDF lines have a Venta without VAT")
        if self.f.sort == "ads_cost" and not self.ads:
            # No ads column with the toggle OFF: every row ties and the unique key orders them. Never a constant
            # term: Postgres reads `ORDER BY 0` as a column position and rejects `ORDER BY NULL`.
            return (rows.c.rk.asc(),)
        if self.f.sort == "total_tp" and not self.tp:
            # The router answers 422 first; never a silent fallback to another order.
            raise ValueError("sort=total_tp needs costos_tp: there is no Total TP without it")
        if self.f.sort == "listing_kind":
            rank = rows.c.get("listing_rank")
            if rank is None:
                # The group view's nodes have no kind: the router answers 422 first, never a silent other order.
                raise ValueError("sort=listing_kind has no rank on the group view")
            # Another ML type, then no type at all, go last either way: only the known kinds turn around.
            residual = case((rank >= OTHER_RANK, rank), else_=0)
            return (
                residual.asc(),
                rank.desc() if self.f.sort_desc else rank.asc(),
                rows.c.gross.desc().nulls_last(),
                rows.c.rk.asc(),
            )
        column = sort_cols[self.f.sort]
        if column is None:
            # A sell out column with `sell_in_out` OFF: every row ties and the unique key orders them,
            # like the ads cost with its toggle OFF.
            return (rows.c.rk.asc(),)
        descending = self.f.sort_desc if self.f.sort != "ageing" else not self.f.sort_desc
        return ((column.desc() if descending else column.asc()).nulls_last(), rows.c.rk.asc())

    def page(
        self, limit: Optional[int], offset: int = 0, apply_alerts: bool = True, with_series: bool = True
    ) -> List[Row]:
        rows = self.rows(apply_alerts=apply_alerts)
        q = select(rows).order_by(*self._ordered(rows))
        if limit is not None:
            q = q.limit(limit).offset(offset)
        return self._rows_of(q, with_series=with_series)

    def product_count(self) -> int:
        """How many product rows the board holds (an opened group: how many
        products it summed)."""
        rows = self.rows()
        return int(self.db.execute(select(func.count()).select_from(rows)).scalar() or 0)

    def passing_products(self) -> Tuple[FrozenSet[int], FrozenSet[int]]:
        """(every product with a row under the pair filters, the ones whose row passes the row filters too), by
        product: what the Auditoría de stock lists for the same filters (`stock_audit.passing_products`)."""
        if self.f.group_by != "product":
            raise ValueError("passing_products needs group_by=product")
        every, passing = self._row_table(""), self.rows()

        def ids(rows: Any) -> FrozenSet[int]:
            return frozenset(int(p) for (p,) in self.db.execute(select(rows.c.product)))

        return ids(every), ids(passing)

    def ordered_keys(self, limit: Optional[int]) -> List[str]:
        """The keys of every row of the filtered board, in board order, at
        most `limit` of them (all when None): what a multi-transaction reader (the CSV export)
        fixes up front so a change between its pages can never repeat or drop
        a row."""
        rows = self.rows()
        q = select(rows.c.rk).order_by(*self._ordered(rows)).limit(limit)
        return [str(rk) for (rk,) in self.db.execute(q)]

    def rows_for_keys(self, keys: List[str], with_series: bool = False, with_details: bool = True) -> List[Row]:
        """The rows of `keys`, in THAT order. A key no longer on the filtered
        board (its rows stopped matching the filters since the keys were
        taken) is skipped -- never replaced by another row. `with_details=False`:
        the figures only, without the pair details (publication, SKU, brand,
        thumbnail) a caller that only sums the figures never reads."""
        if not keys:
            return []
        rows = self.rows()
        found = {
            row.key: row for row in self._rows_of(select(rows).where(rows.c.rk.in_(keys)), with_series, with_details)
        }
        return [found[key] for key in keys if key in found]

    def _keyed_members(self, members: Sequence[Tuple[str, str, Decimal]]) -> Any:
        """`members` (group key, row key, factor) as a SELECT: ONE JSON parameter of triples unnested server side
        (~10k members: three arrays of N binds cost the driver and the server N literals each). The factor travels
        as text, so the numeric it is cast to is the exact Decimal. PostgreSQL only, like the temp tables."""
        payload = json.dumps([[gk, rk, str(factor)] for gk, rk, factor in members])
        member = func.jsonb_array_elements(cast(literal(payload), JSONB)).table_valued("value").alias("member")
        return select(
            member.c.value.op("->>")(literal(0)).label("gk"),
            member.c.value.op("->>")(literal(1)).label("rk"),
            cast(member.c.value.op("->>")(literal(2)), Numeric).label("factor"),
        ).subquery("members")

    def sums_by(
        self, members: Sequence[Tuple[str, str, Decimal]], *, sin_iva: bool = False
    ) -> Dict[str, Dict[str, Any]]:
        """Per group key, the figures of its member rows added up IN SQL over `rows()` itself (pubml-lentitud: the
        Auditoría by brand sums ~10.000 publication rows; reading each as a `Row` cost seconds). A member is (group
        key, row key, units factor); a row key off the board adds nothing, a key listed twice adds twice. Each row's
        figure is taken as `_rows_of` takes it before adding: money rounded to the cent (`cents`: the columns are
        numeric, and Postgres' `round` is half away from zero like ROUND_HALF_UP), counts truncated (`int`), units
        times the factor. A group without any row on the board is absent.

        Keys: `rows` (how many rows added), `units_7d`, `units_30d`, `units_period` (the units over the filter's
        period, `date_from`..`date_to`), `gross`, `tg`, `mtg`, `costo`, the
        `ConSo` sell out fields (None without `sell_in_out`), `last_sale_at`
        (the latest), `ageing_sold` (the least ageing of the rows that sold) and `ageing_unsold` (the most of the
        ones that never did, never below 0). `sin_iva`: `gross` is the Venta without VAT (canal=fuera only)."""
        if sin_iva and not self.net:
            raise ValueError("sin_iva needs canal=fuera: only the PDF lines have a Venta without VAT")
        if not members:
            return {}
        m = self._keyed_members(members)
        rows = self.rows()
        R = rows.c

        def money(column: Any) -> Any:
            return func.sum(func.round(func.coalesce(column, 0), 2))

        def count(column: Any) -> Any:
            return func.sum(func.trunc(func.coalesce(column, 0)))

        columns = [
            m.c.gk,
            func.count().label("rows"),
            func.sum(func.trunc(func.coalesce(R.w7d, 0)) * m.c.factor).label("units_7d"),
            func.sum(func.trunc(func.coalesce(R.w30d, 0)) * m.c.factor).label("units_30d"),
            func.sum(func.trunc(func.coalesce(R.units, 0)) * m.c.factor).label("units_period"),
            money(R.gross_net if sin_iva else R.gross).label("gross"),
            money(R.tg).label("tg"),
            money(R.mtg).label("mtg"),
            money(R.costo).label("costo"),
            func.max(R.last_at).label("last_at"),
            func.max(R.ref_day).filter(R.last_at.isnot(None)).label("sold_ref"),
            func.min(R.ref_day).filter(R.last_at.is_(None)).label("unsold_ref"),
        ]
        if self.sell:
            columns += [
                money(R.sell_out).label("sell_out"),
                money(R.m_sell_out).label("m_sell_out"),
                count(R.sell_out_lineas).label("sell_out_lineas"),
            ]
        q = select(*columns).select_from(m.join(rows, R.rk == m.c.rk)).group_by(m.c.gk)
        out: Dict[str, Dict[str, Any]] = {}
        for r in self.db.execute(q).mappings():
            sold, unsold = as_date(r["sold_ref"]), as_date(r["unsold_ref"])
            sums = {
                "rows": int(r["rows"]),
                "units_7d": r["units_7d"],
                "units_30d": r["units_30d"],
                "units_period": r["units_period"],
                "gross": r["gross"],
                "tg": r["tg"],
                "mtg": r["mtg"],
                "costo": r["costo"],
                "last_sale_at": as_aware(as_datetime(r["last_at"])),
                "ageing_sold": (self.today - sold).days if sold else None,
                "ageing_unsold": max((self.today - unsold).days, 0) if unsold else None,
            }
            sell = {"sell_out": None, "m_sell_out": None, "sell_out_lineas": None}
            if self.sell:
                sell.update(sell_out=r["sell_out"], m_sell_out=r["m_sell_out"])
                sell.update(sell_out_lineas=int(r["sell_out_lineas"]))
            out[str(r["gk"])] = {**sums, **sell}
        return out

    def found_keys(self, keys: Sequence[str]) -> set:
        """Which of `keys` the filtered board has a row for (`rows_for_keys` skips the others)."""
        if not keys:
            return set()
        m = self._keyed_members([(key, key, Decimal(1)) for key in keys])
        rows = self.rows()
        return {str(k) for (k,) in self.db.execute(select(rows.c.rk).select_from(m.join(rows, rows.c.rk == m.c.rk)))}

    def series_of(self, keys: Sequence[str]) -> Dict[str, Tuple[List[int], List[Optional[float]]]]:
        """The 90-day units and markups (`read_series`) of the keys among `keys` that sold a day of them; the others,
        0 units and no markup every day, are absent."""
        if not keys:
            return {}
        return self._series_values(self._series_statement(self.filtered_pairs(), dict.fromkeys(keys)))

    def _rows_of(self, q: Any, with_series: bool, with_details: bool = True) -> List[Row]:
        out = []
        for r in self.db.execute(q).mappings():
            ref_day = as_date(r["ref_day"])
            row = Row(
                key=str(r["rk"]),
                product_item_id=int(r["product"]) if r["product"] is not None else NO_PRODUCT,
                mla=None if not self.by_pub else r["rk"],
                title=r["title"] or "Sin producto",
                publications_count=int(r["pubs"] or 0),
                units=int(r["units"] or 0),
                gross=cents(r["gross"]),
                tg=cents(r["tg"]),
                mtg=cents(r["mtg"]),
                costo=cents(r["costo"]),
                prev_tg=_nullable_cents(r["prev_tg"]),
                prev_mtg=_nullable_cents(r["prev_mtg"]),
                prev_costo=cents(r["prev_costo"]),
                ads_cost=cents(r["ads_cost"]) if self.ads else None,
                **self._tp_of(r),
                **self._tp_cost_of(r),
                **self._sell_of(r),
                last_sale_at=as_aware(as_datetime(r["last_at"])),
                windows={name: int(r[f"w{name}"] or 0) for name, _ in WINDOWS},
                units_24h=int(r["u24"] or 0),
                ageing_days=(self.today - ref_day).days if ref_day else None,
                stock=int(r["stock"]) if r["stock"] is not None else None,
                flags={name for name in self.alert_names if r[f"a_{name}"]},
                canal=self._canal_of(r),
                gross_net=cents(r["gross_net"]) if self.net else None,
            )
            out.append(row)
        self._decorate(out, with_series=with_series, with_details=with_details)
        return out

    def _on_page(self, fp: Any, by_key: Dict[str, Row]) -> Any:
        """The page's pairs, filtered on the RAW key column (an int product
        id or an MLA), never on the cast `rk`: the planner can estimate the
        former, and a sound estimate keeps it from nesting loops over the
        request's lines table."""
        if not self.by_pub:
            return fp.c.product.in_([int(key) for key in by_key])
        return fp.c.mla.in_(list(by_key))

    def _decorate(self, rows: List[Row], with_series: bool = True, with_details: bool = True) -> None:
        """The page's pair details (publication data, product data, the last
        sale timestamp) and its 90-day series: TWO bulk statements for the
        whole page, never one per row."""
        if not rows:
            return
        by_key = {row.key: row for row in rows}
        fp = self.filtered_pairs()
        if with_details:
            detail = select(
                fp.c.rk,
                fp.c.product,
                fp.c.mla,
                fp.c.units,
                fp.c.codigo,
                fp.c.marca,
                fp.c.descripcion,
                fp.c.store_id,
                fp.c.status,
                fp.c.listing_type,
                fp.c.listing_kind,
                fp.c.is_catalog,
                fp.c.is_full,
                fp.c.pub_title.label("title"),
                fp.c.thumbnail,
            ).where(self._on_page(fp, by_key))
            pairs_of: Dict[str, List[Any]] = {}
            for d in self.db.execute(detail).mappings():
                pairs_of.setdefault(str(d["rk"]), []).append(d)
            for key, details in pairs_of.items():
                row = by_key[key]
                main = next((d for d in details if d["product"] == row.product_item_id and d["codigo"]), None)
                main = main or next((d for d in details if d["codigo"]), None)
                if main is not None:
                    row.sku, row.marca = main["codigo"], main["marca"]
                    if not self.by_pub and main["descripcion"]:
                        row.title = main["descripcion"]
                if row.mla is not None:
                    own = next((d for d in details if d["mla"] == row.mla), details[0])
                    row.pub = Pub(
                        mla=row.mla,
                        store_id=own["store_id"],
                        status=own["status"],
                        listing_type=own["listing_type"],
                        listing_kind=own["listing_kind"],
                        is_catalog=bool(own["is_catalog"]),
                        is_full=bool(own["is_full"]),
                        title=own["title"],
                        thumbnail=own["thumbnail"],
                    )
                    row.thumbnail = own["thumbnail"]
                else:
                    ranked = sorted(details, key=lambda d: (-int(d["units"] or 0), d["mla"]))
                    row.thumbnail = next((d["thumbnail"] for d in ranked if d["thumbnail"]), None)

        if not with_series:
            # Callers with no sparklines (the CSV export) skip the page's
            # most expensive read: the 90-day daily series.
            return
        self.read_series(by_key, self._series_statement(fp, by_key))

    def _series_statement(self, fp: Any, keys: Any) -> Any:
        """The 90-day daily sums (`rk`, `day`, `units`, `tg`, `costo`) of the filtered pairs of `keys` (`_on_page`):
        only the days a key sold, so a key that never sold in them has no row."""
        L = self.lines
        # ponytail: the 90-day sparklines (and the KPI series) read `board_lines`, so with the toggle ON they stay
        # BEFORE ads while the row's markup/Total Gauss are after them. Revisit with the owner's answer on whether
        # to subtract ads per day (needs ads lines over the 90-day series range) or hide the series when ON. The same
        # holds for the account-level spend of position 2: the KPI value drops by it, its series does not.
        return (
            select(
                fp.c.rk,
                L.c.day,
                func.sum(L.c.units).label("units"),
                func.sum(L.c.mtg).label("tg"),
                func.sum(L.c.mcosto).label("costo"),
            )
            .select_from(fp)
            .join(L, and_(L.c.product == fp.c.product, L.c.mla == fp.c.mla))
            .where(
                self._on_page(fp, keys),
                L.c.day.between(self._day(self.series_from), self._day(self.f.date_to)),
            )
            .group_by(fp.c.rk, L.c.day)
        )

    def read_series(self, by_key: Dict[str, Row], series: Any) -> None:
        """Fill every row's 90-day series from `series` (`rk`, `day`, `units`,
        `tg`, `costo` per key and day)."""
        values = self._series_values(series)
        for key, row in by_key.items():
            # A key without a sold day is 0 units and no markup every day.
            row.series_units, row.series_markup = values.get(key) or ([0] * SERIES_DAYS, [None] * SERIES_DAYS)

    def _series_values(self, series: Any) -> Dict[str, Tuple[List[int], List[Optional[float]]]]:
        """The 90-day units and markups of each key `series` has a row for. Only the keys with a sold day get their
        sums (pubml-lentitud: most of the ~10.000 publications an Auditoría by brand reads have none)."""
        units: Dict[str, List[int]] = {}
        tg: Dict[str, List[Decimal]] = {}
        costo: Dict[str, List[Decimal]] = {}
        days: Dict[str, Set[int]] = {}  # the days each key has a row for: only those can have a cost
        for s in self.db.execute(series).mappings():
            key, index = str(s["rk"]), (as_date(s["day"]) - self.series_from).days
            if key not in units:
                units[key] = [0] * SERIES_DAYS
                tg[key] = [Decimal("0")] * SERIES_DAYS
                costo[key] = [Decimal("0")] * SERIES_DAYS
                days[key] = set()
            days[key].add(index)
            units[key][index] += int(s["units"] or 0)
            tg[key][index] += Decimal(str(s["tg"] or 0))
            costo[key][index] += Decimal(str(s["costo"] or 0))
        # The markup of a day from that day's sums rounded to the cent, like
        # the row's own markup.
        # A day without cost has no markup (`markup_of`): skipped before rounding, it is most of the 90 days of most
        # rows (pubml-lentitud: 1.9 M roundings for the 10.000 rows of an Auditoría by brand).
        out: Dict[str, Tuple[List[int], List[Optional[float]]]] = {}
        for key, day_units in units.items():
            markups: List[Optional[float]] = [None] * SERIES_DAYS
            for i in days[key]:
                if costo[key][i]:
                    markups[i] = _round1(markup_of(cents(tg[key][i]), cents(costo[key][i])))
            out[key] = (day_units, markups)
        return out

    # ── the "Agrupado" view: the surviving products' pairs, as a tree of nodes ──

    @property
    def _node_level(self) -> int:
        """The tree level the "group" view reads: the one below the scope."""
        level = len(self.scope)
        if level >= self.group_levels:
            raise ValueError(f"Below a path of {level} keys under {self.f.dimension!r} there are products, not nodes")
        return level

    def _group_source(self, level: Optional[int] = None) -> Any:
        """The pairs of the products that pass EVERY filter (row filters
        included, decided per product like the product view), each with the
        keys and labels of its levels, the product's stock counted once per
        node at `level` (default: the level being read)."""
        joined, fp = self._members("")
        return grouping.grouped_pairs(joined, fp, grouping.stock_table(), self._node_level if level is None else level)

    def group_rows(self) -> Any:
        """One row per node of the level below the scope (a subquery named like
        the product rows' columns so `_ordered` serves both): `rk` its key,
        `title` its name, the sums, the markups as the RATIO of the sums, the
        reference day of its ageing (its most recent sale, else its oldest
        publication) and its stock (each product once). Nodes with no unit in
        the period drop out under "solo con ventas"."""
        level = self._node_level
        gp = self._group_source(level)
        key = gp.c[grouping.key_column(level)]
        g = (
            select(
                key.label("rk"),
                func.max(gp.c[grouping.label_column(level)]).label("label"),
                func.sum(gp.c.first_in_group).label("products"),
                self._publications_count(gp.c.mla).label("pubs"),
                *(func.sum(gp.c[name]).label(name) for name in grouping.sum_columns(gp)),
                func.max(gp.c.last_day).label("last_day"),
                func.max(gp.c.last_at).label("last_at"),
                func.min(gp.c.start_day).label("start_day"),
                func.sum(case((gp.c.first_in_group == 1, gp.c.stock), else_=None)).label("stock"),
                *self._canal_columns(gp),
                *self._shipping_cost(gp),
            )
            .group_by(key)
            .subquery("g")
        )
        markup = case((g.c.costo > 0, g.c.mtg * 100 / g.c.costo), else_=None)
        markup_prev = case((g.c.prev_costo > 0, g.c.prev_mtg * 100 / g.c.prev_costo), else_=None)
        q = select(
            *(c for c in g.c if c.name != "label"),
            grouping.title_of(self.levels[level], g.c.rk, g.c.label).label("title"),
            markup.label("markup"),
            markup_prev.label("markup_prev"),
            (markup - markup_prev).label("markup_delta"),
            func.coalesce(g.c.last_day, g.c.start_day).label("ref_day"),
            *self._sell_sort_columns(g),
        )
        if self.f.sort == "operations" or self.f.count_operations:
            ops = self._group_operations(gp, key)
            q = q.add_columns(func.coalesce(ops.c.operations, 0).label("operations")).outerjoin(ops, ops.c.rk == g.c.rk)
        if self.f.solo_con_ventas:
            q = q.where(self._has_activity(g.c))
        return q.subquery("group_rows")

    def _group_operations(self, gp: Any, key: Any) -> Any:
        """Each node's operations of the period: the packs or lone orders (`group_key`) with a sold line of one of
        its pairs -- `_operations`' count (the Operaciones KPI), per node. A pack with two pairs of the node counts
        once; ML and fuera lines alike (`_read_lines`, keyed)."""
        f = self.f
        lines = self._held_lines(
            "board_group_ops_lines",
            self._read_lines([day_bounds(f.date_from, f.date_to)], keyed=True),
            ("product", "mla", "day", "group_key"),
        )
        return (
            self._in_mla_set(
                select(key.label("rk"), func.count(func.distinct(lines.c.group_key)).label("operations"))
                .select_from(gp)
                .join(lines, and_(lines.c.product == gp.c.product, lines.c.mla == gp.c.mla)),
                lines.c.mla,
            )
            .group_by(key)
            .subquery("group_ops")
        )

    def group_counts(self) -> Tuple[int, int]:
        """`(nodes, nodes with units in the period)` of the level below the
        scope over the whole filtered set -- the page's total and its "con
        rotación" count."""
        rows = self.group_rows()
        total, with_sales = self.db.execute(
            select(func.count(), func.coalesce(func.sum(case((rows.c.units > 0, 1), else_=0)), 0)).select_from(rows)
        ).one()
        return int(total), int(with_sales)

    def group_page(self, limit: Optional[int], offset: int = 0, with_series: bool = True) -> List[Row]:
        rows = self.group_rows()
        q = select(rows).order_by(*self._ordered(rows))
        if limit is not None:
            q = q.limit(limit).offset(offset)
        return self._group_rows_of(q, with_series)

    def _group_rows_of(self, q: Any, with_series: bool) -> List[Row]:
        level = self._node_level
        out = []
        for r in self.db.execute(q).mappings():
            ref_day = as_date(r["ref_day"])
            out.append(
                Row(
                    key=str(r["rk"]),
                    product_item_id=NO_PRODUCT,
                    mla=None,
                    title=r["title"],
                    level=self.levels[level],
                    child_level=self.levels[level + 1],
                    **self._sums_of(r, ref_day),
                    products_count=int(r["products"] or 0),
                    operations=int(r["operations"]) if "operations" in r else None,
                    canal=self._canal_of(r),
                )
            )
        if out and with_series:
            by_key = {row.key: row for row in out}
            gp, L = self._group_source(level), self.lines
            key = gp.c[grouping.key_column(level)]
            series = (
                select(
                    key.label("rk"),
                    L.c.day,
                    func.sum(L.c.units).label("units"),
                    func.sum(L.c.mtg).label("tg"),
                    func.sum(L.c.mcosto).label("costo"),
                )
                .select_from(gp)
                .join(L, and_(L.c.product == gp.c.product, L.c.mla == gp.c.mla))
                .where(
                    key.in_(list(by_key)),
                    L.c.day.between(self._day(self.series_from), self._day(self.f.date_to)),
                )
                .group_by(key, L.c.day)
            )
            self.read_series(by_key, series)
        return out

    def _sums_of(self, r: Any, ref_day: Optional[date]) -> Dict[str, Any]:
        """The `Row` fields a node's or leaf's summed columns fill."""
        return dict(
            publications_count=int(r["pubs"] or 0),
            units=int(r["units"] or 0),
            gross=cents(r["gross"]),
            gross_net=cents(r["gross_net"]) if self.net else None,
            tg=cents(r["tg"]),
            mtg=cents(r["mtg"]),
            costo=cents(r["costo"]),
            prev_tg=_nullable_cents(r["prev_tg"]),
            prev_mtg=_nullable_cents(r["prev_mtg"]),
            prev_costo=cents(r["prev_costo"]),
            ads_cost=cents(r["ads_cost"]) if self.ads else None,
            **self._tp_of(r),
            **self._tp_cost_of(r),
            **self._sell_of(r),
            last_sale_at=as_aware(as_datetime(r["last_at"])),
            windows={name: int(r[f"w{name}"] or 0) for name, _ in WINDOWS},
            units_24h=int(r["u24"] or 0),
            ageing_days=(self.today - ref_day).days if ref_day else None,
            stock=int(r["stock"]) if r["stock"] is not None else None,
        )

    def _tp_of(self, r: Any) -> Dict[str, Any]:
        """The `Row`/`Kpis` TP fields of a summed row: none with "Costos TP" OFF."""
        if not self.tp:
            return {}
        return dict(total_tp=_nullable_cents(r["tg_tp"]), tp_incompletos=int(r["tp_incompletos"] or 0))

    def _tp_cost_of(self, r: Any) -> Dict[str, Any]:
        """The `Row` fields of the TP store's part of a summed row: none with "Costos TP" OFF."""
        if not self.tp:
            return {}
        return dict(tp_units=int(r["tp_units"] or 0), tp_costo=cents(r["tp_costo"]))

    def _sell_of(self, r: Any, remanente: Optional[Remanente] = None) -> Dict[str, Any]:
        """The `Row`/`Kpis` sell out fields of a summed row: none with `sell_in_out` OFF; with "Costos TP" ON the
        markup population of a TP operation is its TP one (see `ConSo`). `remanente` (the KPIs only, `remanente`): added to the
        sell out and its pending / estimated counts, never to the markup population (it has no sold line, so no
        cost); `sell_out_remanente` says how much of the sell out it is."""
        if not self.sell:
            return {}
        sell = dict(
            sell_out=cents(r["sell_out"]),
            m_sell_out=cents(r["m_sell_out"]),
            sell_out_pendientes=int(r["sell_out_pendientes"] or 0),
            sell_out_estimados=int(r["sell_out_estimados"] or 0),
            sell_out_lineas=int(r["sell_out_lineas"] or 0),
            cupon_aportes=cents(r["cupon_aportes"]) if self.cupones else None,
            m_cupon_aportes=cents(r["m_cupon_aportes"]) if self.cupones else None,
        )
        if remanente is not None and remanente.suma:
            sell["sell_out"] += remanente.monto_ars
            sell["sell_out_pendientes"] += remanente.pendientes
            sell["sell_out_estimados"] += remanente.estimados
            sell["sell_out_remanente"] = remanente.monto_ars
        return sell

    def remanente(self, desde: Optional[date] = None, hasta: Optional[date] = None) -> Optional[Remanente]:
        """What the monto total campaigns ending in the period add to the totals with no row to carry it
        (sell-in-sell-out T26b2, owner: "Está bien que sume al total"; `resumen.remanentes`): their "Asignado sin
        ventas" and "Sin asignar", once per campaign, on its `fecha_hasta`, in ARS. None with `sell_in_out` OFF.

        Filters: the UNFILTERED view (`is_unfiltered`, no node scope, no product) counts every such campaign; any
        filter, PM scope, node or product narrows it to the campaigns whose groups reach a product of the pairs
        that survive the filters (the very pairs the KPI rows sum), so a brand filter keeps its brand's campaigns
        and drops the others'. On canal=ml a PM scope also narrows the amount: only the "Asignado sin ventas" of the
        products the PM sees, and the "Sin asignar" (no product's) only of a campaign whose whole reach they see, so one PM
        never sees another brand's money. One statement when no campaign ends in the period, never one per
        campaign. `desde` / `hasta`: another period's (the comparison's), the board's own by default."""
        if not self.sell:
            return None
        items = None
        if self.scope or self.product_item_id is not None or not is_unfiltered(self.f, self.scope_pairs):
            joined, fp = self._members("", narrow=True)
            items = select(fp.c.product).select_from(joined)
        visibles = None
        # The brand scope is ML's (owner 09/12): por fuera and Todo are bounded by the seller scope the pairs already
        # carry (`items`), never by brand, so a seller without brands still sees their campaigns' remainder.
        if self.scope_pairs is not None and self.canal == "ml":
            # Fail closed like the pairs: an empty scope sees no product.
            visibles = select(P.item_id).where(
                tuple_(func.upper(P.marca), func.upper(P.categoria)).in_(self.scope_pairs)
                if self.scope_pairs
                else false()
            )
        return remanentes(self.db, desde or self.f.date_from, hasta or self.f.date_to, items, visibles=visibles)

    # ── the leaves of the whole tree: one row per (path, product), for the CSV ──

    def leaf_rows(self) -> Any:
        """One row per (path of group levels, product): the product with only
        the sales of that path (a product selling in two stores is one leaf
        under each), its sums like a node's and the display names of the path's
        levels as `t0..tN`. Ordered by `_leaf_order`. Needs `through_leaves`."""
        if self.scope or self.key_levels != self.group_levels:
            raise ValueError("The leaves are read over the whole tree (no scope, `through_leaves=True`)")
        level = self.group_levels - 1
        gp = self._group_source(level)
        path = [gp.c[grouping.key_column(i)] for i in range(self.group_levels)]
        g = (
            select(
                *(key.label(grouping.key_column(i)) for i, key in enumerate(path)),
                *(
                    func.max(gp.c[grouping.label_column(i)]).label(grouping.label_column(i))
                    for i in range(self.group_levels)
                ),
                gp.c.product.label("product"),
                cast(gp.c.product, String).label("rk"),
                func.max(gp.c.title).label("title"),
                func.max(gp.c.codigo).label("sku"),
                func.max(gp.c.marca).label("marca"),
                self._publications_count(gp.c.mla).label("pubs"),
                *(func.sum(gp.c[name]).label(name) for name in grouping.sum_columns(gp)),
                func.max(gp.c.last_day).label("last_day"),
                func.max(gp.c.last_at).label("last_at"),
                func.min(gp.c.start_day).label("start_day"),
                func.sum(case((gp.c.first_in_group == 1, gp.c.stock), else_=None)).label("stock"),
                *self._shipping_cost(gp),
            )
            .group_by(*path, gp.c.product)
            .subquery("g")
        )
        markup = case((g.c.costo > 0, g.c.mtg * 100 / g.c.costo), else_=None)
        markup_prev = case((g.c.prev_costo > 0, g.c.prev_mtg * 100 / g.c.prev_costo), else_=None)
        q = select(
            *g.c,
            *(
                grouping.title_of(self.levels[i], g.c[grouping.key_column(i)], g.c[grouping.label_column(i)]).label(
                    f"t{i}"
                )
                for i in range(self.group_levels)
            ),
            markup.label("markup"),
            markup_prev.label("markup_prev"),
            (markup - markup_prev).label("markup_delta"),
            func.coalesce(g.c.last_day, g.c.start_day).label("ref_day"),
            *self._sell_sort_columns(g),
        )
        if self.f.solo_con_ventas:
            q = q.where(self._has_activity(g.c))
        return q.subquery("leaf_rows")

    def _leaf_order(self, rows: Any) -> Any:
        """Path by path (names, then the keys that settle equal names), and the
        board's sort among the products of one path; the product closes it."""
        names = [func.lower(rows.c[f"t{i}"]) for i in range(self.group_levels)]
        keys = [rows.c[grouping.key_column(i)] for i in range(self.group_levels)]
        return (*names, *keys, *self._ordered(rows))

    def leaf_keys(self, limit: Optional[int]) -> List[Tuple[str, ...]]:
        """The key of every leaf -- the keys of its path, then its product --
        in export order, at most `limit` (all when None): what the CSV export fixes up front so
        a change between its pages can never repeat or drop a row."""
        rows = self.leaf_rows()
        path = [rows.c[grouping.key_column(i)] for i in range(self.group_levels)]
        q = select(*path, rows.c.rk).order_by(*self._leaf_order(rows)).limit(limit)
        return [tuple(str(part) for part in row) for row in self.db.execute(q)]

    def leaves_for_keys(self, keys: List[Tuple[str, ...]]) -> List[Row]:
        """The leaves of `keys`, in THAT order; one no longer on the board is
        skipped, never replaced."""
        if not keys:
            return []
        rows = self.leaf_rows()
        path = [rows.c[grouping.key_column(i)] for i in range(self.group_levels)]
        wanted = [(*key[:-1], int(key[-1])) for key in keys]
        found = {}
        for r in self.db.execute(select(rows).where(tuple_(*path, rows.c.product).in_(wanted))).mappings():
            ref_day = as_date(r["ref_day"])
            names = [r[f"t{i}"] for i in range(self.group_levels)]
            row = Row(
                key=str(r["rk"]),
                product_item_id=int(r["product"]),
                mla=None,
                title=r["title"] or "Sin producto",
                sku=r["sku"],
                marca=r["marca"],
                level=grouping.PRODUCT_LEVEL,
                path=names,
                **self._sums_of(r, ref_day),
            )
            found[(*(str(r[grouping.key_column(i)]) for i in range(self.group_levels)), str(r["product"]))] = row
        return [found[key] for key in keys if key in found]

    def kpis(self) -> Kpis:
        rows = self.rows()

        def prev_sum(column: Any) -> Any:
            # Unledgered comparison days make the previous money NULL (a 0 would read as "no profit before");
            # a covered comparison with no row left is a real 0, like with the toggle OFF.
            return func.sum(column) if self.ads and not self.prev_ads_covered else func.coalesce(func.sum(column), 0)

        totals = (
            self.db.execute(
                select(
                    func.coalesce(func.sum(rows.c.units), 0).label("units"),
                    func.coalesce(func.sum(rows.c.gross), 0).label("gross"),
                    func.coalesce(func.sum(rows.c.tg), 0).label("tg"),
                    func.coalesce(func.sum(rows.c.mtg), 0).label("mtg"),
                    func.coalesce(func.sum(rows.c.costo), 0).label("costo"),
                    func.coalesce(func.sum(rows.c.prev_units), 0).label("prev_units"),
                    func.coalesce(func.sum(rows.c.prev_gross), 0).label("prev_gross"),
                    prev_sum(rows.c.prev_tg).label("prev_tg"),
                    prev_sum(rows.c.prev_mtg).label("prev_mtg"),
                    func.coalesce(func.sum(rows.c.prev_costo), 0).label("prev_costo"),
                    *(
                        [func.sum(rows.c.tg_tp).label("tg_tp"), func.sum(rows.c.tp_incompletos).label("tp_incompletos")]
                        if self.tp
                        else []
                    ),
                    *(
                        func.coalesce(func.sum(rows.c[name]), 0).label(name)
                        for name in (grouping.SELL_SUM_COLUMNS if self.sell else ())
                    ),
                    *(
                        func.coalesce(func.sum(rows.c[name]), 0).label(name)
                        for name in (grouping.COUPON_SUM_COLUMNS if self.cupones else ())
                    ),
                    *(
                        func.coalesce(func.sum(rows.c[name]), 0).label(name)
                        for name in (grouping.NET_SUM_COLUMNS if self.net else ())
                    ),
                    func.count().label("rows"),
                    func.coalesce(func.sum(case((rows.c.units > 0, 1), else_=0)), 0).label("with_sales"),
                    func.avg(self._days_since(rows.c.ref_day)).label("ageing_avg"),
                    *(
                        func.coalesce(func.sum(case((rows.c.ageing_bucket == name, 1), else_=0)), 0).label(name)
                        for name in AGEING_BUCKETS
                    ),
                )
            )
            .mappings()
            .one()
        )

        # Daily series of the period: the rows' pairs, one statement.
        joined, fp = self._members("", narrow=True)
        days = (self.f.date_to - self.f.date_from).days + 1
        L = self.lines
        series = (
            select(
                L.c.day,
                func.sum(L.c.units).label("units"),
                func.sum(L.c.gross).label("gross"),
                *([func.sum(L.c.gross_net).label("gross_net")] if self.net else []),
                func.sum(L.c.tg).label("tg"),
                func.sum(L.c.mtg).label("mtg"),
                func.sum(L.c.mcosto).label("costo"),
            )
            .select_from(joined)
            .join(L, and_(L.c.product == fp.c.product, L.c.mla == fp.c.mla))
            .where(L.c.day.between(self._day(self.f.date_from), self._day(self.f.date_to)))
            .group_by(L.c.day)
        )
        s_units, s_gross = [0] * days, [Decimal("0")] * days
        s_tg, s_costo = [Decimal("0")] * days, [Decimal("0")] * days
        s_mtg = [Decimal("0")] * days
        s_net = [Decimal("0")] * days if self.net else None
        for s in self.db.execute(series).mappings():
            i = (as_date(s["day"]) - self.f.date_from).days
            s_units[i] = int(s["units"] or 0)
            # Each point is money like any other: rounded to the cent.
            s_gross[i] = cents(s["gross"])
            if s_net is not None:
                s_net[i] = cents(s["gross_net"])
            s_tg[i] = cents(s["tg"])
            s_mtg[i] = cents(s["mtg"])
            s_costo[i] = cents(s["costo"])
        operations, prev_operations, s_operations = self._operations(joined, fp, days)
        dec = cents
        ads = self._ads_kpis() if self.ads else None
        # Position 2: the spend no row owns comes off the totals (never off a row, never off the denominator).
        now = self.account.display_net + self.account.brand if self.ads_all else Decimal(0)
        before = self.account.prev_display_net + self.account.prev_brand if self.ads_all else Decimal(0)

        def minus_prev(value: Any) -> Optional[Decimal]:
            if value is None or (self.ads_all and not self.prev_account_covered):
                return None
            return cents(value) - cents(before)

        cupones = {}
        if self.cupones:
            cupones["cupon_costo"] = self._coupon_cost(joined, fp)
            if cupones["cupon_costo"] or totals["cupon_aportes"]:
                cupones.update(self._coupon_extras(joined, fp))

        return Kpis(
            units=int(totals["units"]),
            gross=dec(totals["gross"]),
            tg=dec(totals["tg"]) - cents(now),
            mtg=dec(totals["mtg"]) - cents(now),
            costo=dec(totals["costo"]),
            prev_units=int(totals["prev_units"]),
            prev_gross=dec(totals["prev_gross"]),
            prev_tg=minus_prev(totals["prev_tg"]),
            prev_mtg=minus_prev(totals["prev_mtg"]),
            prev_costo=dec(totals["prev_costo"]),
            rows=int(totals["rows"]),
            with_sales=int(totals["with_sales"]),
            ageing_avg=float(totals["ageing_avg"]) if totals["ageing_avg"] is not None else None,
            up_to_30=int(totals["up_to_30"]),
            from_31_to_60=int(totals["from_31_to_60"]),
            over_60=int(totals["over_60"]),
            series_units=s_units,
            series_gross=s_gross,
            series_tg=s_tg,
            series_markup=[_round1(markup_of(s_mtg[i], s_costo[i])) for i in range(days)],
            operations=operations,
            prev_operations=prev_operations,
            series_operations=s_operations,
            ads=ads,
            gross_net=dec(totals["gross_net"]) if self.net else None,
            prev_gross_net=dec(totals["prev_gross_net"]) if self.net else None,
            series_gross_net=s_net,
            **cupones,
            **self._tp_of(totals),
            **self._sell_of(totals, self.remanente()),
        )

    def _coupon_extras(self, joined: Any, fp: Any) -> Dict[str, Optional[Decimal]]:
        """For the KPIs of a period with coupons: what the comparison period's sell out (its monto total remainder
        included) and aportes add, made like the period's own, and, with "Costos TP", the period's aportes of the TP
        operations. The comparison's are left out without `compare_coupons`, or when some aportes could not be read. ONE
        statement over the board's lines, plus `remanente`'s."""
        L, f = self.lines, self.f

        def total(name: str, start: date, end: date) -> Any:
            return func.sum(case((L.c.day.between(self._day(start), self._day(end)), L.c[name]), else_=0))

        names = ("sell_out", "m_sell_out", "cupon_aportes", "m_cupon_aportes")
        sums = [total(name, self.prev_from, self.prev_to).label(f"prev_{name}") for name in names]
        if self.tp:
            sums.append(total("tp_cupon_aportes", f.date_from, f.date_to).label("tp_cupon_aportes"))
        query = select(*sums).select_from(joined).join(L, and_(L.c.product == fp.c.product, L.c.mla == fp.c.mla))
        extras = {name: cents(value) for name, value in self.db.execute(query).mappings().one().items()}
        if not self.compare_coupons:
            return {name: value for name, value in extras.items() if not name.startswith("prev_")}
        remanente = self.remanente(self.prev_from, self.prev_to)
        if remanente is not None:
            extras["prev_sell_out"] += remanente.monto_ars
        return extras

    def _operations(self, joined: Any, fp: Any, days: int) -> Tuple[int, int, List[int]]:
        """Operations of the period, of the comparison period and per day of the period: the packs or lone orders
        (`group_key`) with a sold line of a row's pair -- the very lines Facturado and Unidades sum, so a
        cancellation ML did not cover is no operation, and a pack counts once however many of its pairs sell. ONE
        statement over the keyed lines of both periods (the board's per-day lines drop the key). Every line of a
        group shares its `group_date`, so a group falls on one day and the per-day counts add up to the period's."""
        f = self.f
        lines = self._held_lines(
            "board_ops_lines",
            self._read_lines(
                [day_bounds(f.date_from, f.date_to), day_bounds(self.prev_from, self.prev_to)], keyed=True
            ),
            ("product", "mla", "day", "group_key"),
        )
        per_day = self._in_mla_set(
            select(lines.c.day, func.count(func.distinct(lines.c.group_key)).label("n"))
            .select_from(joined)
            .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla)),
            lines.c.mla,
        ).group_by(lines.c.day)
        now, before, series = 0, 0, [0] * days
        for day, n in self.db.execute(per_day):
            day = as_date(day)
            if f.date_from <= day <= f.date_to:
                now += n
                series[(day - f.date_from).days] = n
            elif self.prev_from <= day <= self.prev_to:
                before += n
        return now, before, series

    def _coupon_cost(self, joined: Any, fp: Any) -> Decimal:
        """What the seller-funded coupons took off the period's Total Gauss: the `coupon_fee` charges of the very
        lines it sums, net of what ML gave back and with no IVA, as the sale's net takes them
        (`ml_ventas_desglose.iva`). A coupon ML funds bills no such charge. A sale's coupon falls on each of its
        lines as its Total Gauss does (by quantity in a sale that made exactly 0), so a filter that keeps one of them
        keeps its part. ONE statement, for the KPIs only: no row reads it."""
        f = self.f
        lines = self._read_lines([day_bounds(f.date_from, f.date_to)], tp=self.tp, keyed=True, ml_only=True)
        if not self.use_lines:
            # Derived live, the planner takes the lines for a handful of rows and reads the payments once per line
            # (volume tests' world: 4.3 s against 0.3 s held).
            names = ("product", "mla", "order_id", "qty", "tg", "tg_known", *(("tg_tp",) if self.tp else ()))
            lines = self._materialize(
                self._next_table("board_coupon_lines"),
                select(*(lines.c[name] for name in names)),
                analyze=("product", "mla", "order_id"),
            )
        metrics, item = aliased(MlOrderMetrics), aliased(MlOrderItemOps)
        units = (
            select(func.sum(func.coalesce(item.quantity, 0)))
            .where(item.order_id == lines.c.order_id)
            .correlate(lines)
            .scalar_subquery()
        )
        share = case(
            (metrics.total_gauss != 0, lines.c.tg / metrics.total_gauss),
            else_=cast(lines.c.qty, Numeric) / func.nullif(units, 0),
        )
        source = (
            joined.join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
            .join(MlPaymentOps, MlPaymentOps.order_id == lines.c.order_id)
            .join(MlPaymentCharge, MlPaymentCharge.payment_id == MlPaymentOps.payment_id)
            .join(metrics, metrics.order_id == lines.c.order_id)
        )
        is_tp = None
        if self.tp:
            tp, is_tp = self._tp_join()
            source = source.outerjoin(tp, list(tp.c)[0] == lines.c.mla)
        fee = func.coalesce(MlPaymentCharge.amount, 0) - func.coalesce(MlPaymentCharge.refunded, 0)
        query = (
            select(func.sum(fee * share))
            .select_from(source)
            .where(
                MlPaymentCharge.name == COUPON_FEE,
                MlPaymentCharge.type == "coupon",
                MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
                self._in_gauss(lines, is_tp),
            )
        )
        return cents(self.db.execute(self._in_mla_set(query, lines.c.mla)).scalar())

    def by_shipping(self) -> List[ShippingRow]:
        """The period's sales per shipping type, most billed first: every sold line of a row's pair (the lines
        the KPI strip sums) under its order's logistic mode (`mode_resolution`'s rule, in SQL). Shipping is a
        property of the sale, not of the product, so the type is read per order through its shipment, never from
        the publication. A pack whose orders ship differently is one operation in each of its types. A line
        whose order row is missing still counts, as "desconocido", so the types always add up to Facturado. ONE
        statement."""
        f = self.f
        lines, modo, query = self._shipped_lines(f.date_from)
        modo = modo.label("modo")
        gross = func.sum(lines.c.gross)
        query = query.add_columns(
            modo,
            func.count(func.distinct(lines.c.group_key)).label("operations"),
            func.sum(lines.c.qty).label("units"),
            gross.label("gross"),
        )
        rows = self.db.execute(query.group_by(modo).order_by(gross.desc(), modo)).all()
        return [ShippingRow(modo=m, operations=int(n), units=int(u), gross=cents(g)) for m, n, u, g in rows]

    def _held_lines(self, prefix: str, read: Any, columns: Sequence[str]) -> Any:
        """`read`'s `columns` held in a temp table with statistics, for a statement that joins them to the rows and
        the MLA set: read in place, the planner takes the keyed sold lines for a handful of rows (the pack / order key
        join defeats its estimate) and nests loops over the members and the MLA set once per line (pubml-lentitud,
        prod-sized copy: 3.9 s of a 4.5 s KPI strip, 19 s for the ERP / Full split). The very same lines: only the
        plan changes, never a number. Only under an MLA set (Publicaciones ML): the persisted lines (`use_lines`)
        are estimated right, and Métricas ML's own reads keep main's SQL (`test_board_mla_source_postgres`)."""
        if self.use_lines or self.mla_set is None:
            return read
        return self._materialize(
            self._next_table(prefix),
            select(*(read.c[name] for name in columns)),
            analyze=("product", "mla"),
        )

    def _shipped_lines(self, date_from: date) -> Tuple[Any, Any, Any]:
        """The sold lines from `date_from` to the period's end of the rows that survive the filters, each with its
        order's logistic mode (`mode_resolution`'s rule, in SQL): `(lines, modo, a column-less SELECT over them)`.
        Shipping is an ML order's: the fuera lines have none (vpf-metricas-canal S10). A line whose order row is
        missing still counts, as "desconocido". `by_shipping` and `units_by_fulfillment` both read it."""
        f = self.f
        joined, fp = self._members("", narrow=True)
        lines = self._held_lines(
            "board_shipped_lines",
            self._read_lines([day_bounds(date_from, f.date_to)], keyed=True, ml_only=True),
            ("product", "mla", "order_id", "day", "group_key", "qty", "gross"),
        )
        O, S = aliased(MlOrdersOps), aliased(MlShipmentOps)
        modo = modo_logistico_expr(S.shipment_id, S.logistic_type, O.has_no_shipping_tag)
        query = self._in_mla_set(
            select()
            .select_from(joined)
            .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
            .outerjoin(O, O.order_id == lines.c.order_id)
            .outerjoin(S, S.shipment_id == O.shipping_id)
            .where(lines.c.day.between(self._day(date_from), self._day(f.date_to))),
            lines.c.mla,
        )
        return lines, modo, query

    def units_by_fulfillment(self) -> Dict[str, "ShippingSplit"]:
        """Each publication's 7d / 30d window units split by where they shipped from (auditoria-stock-niveles S3,
        owner: "Full = order with logistic_type 'fulfillment' using the Board's modo_logistico_expr"): Full is a
        line whose order's mode is `fulfillment`, ERP the window's other units, an unknown shipping included (also
        counted apart, `unknown_*`). The windows are the rows' own (`WINDOWS`, ending on the period's last day), so
        ERP + Full is the row's window. A publication without a sold line in the 30d window is absent. ONE
        statement."""
        start_7d, start_30d = self.window_from["7d"], self.window_from["30d"]
        lines, modo, query = self._shipped_lines(min(start_30d, self.f.date_from))

        def units(since: date, condition: Any) -> Any:
            in_window = lines.c.day.between(self._day(since), self._day(self.f.date_to))
            return func.coalesce(func.sum(case((and_(in_window, condition), lines.c.qty), else_=0)), 0)

        full, unknown = modo == MODO_FULL, modo == MODO_DESCONOCIDO
        query = query.add_columns(
            lines.c.mla,
            units(start_7d, true()),
            units(start_30d, true()),
            units(start_7d, full),
            units(start_30d, full),
            units(start_7d, unknown),
            units(start_30d, unknown),
        ).group_by(lines.c.mla)
        out: Dict[str, ShippingSplit] = {}
        for mla, w7, w30, f7, f30, u7, u30 in self.db.execute(query).all():
            if not w30:
                continue
            out[mla] = ShippingSplit(
                full_7d=int(f7),
                full_30d=int(f30),
                erp_7d=int(w7) - int(f7),
                erp_30d=int(w30) - int(f30),
                unknown_7d=int(u7),
                unknown_30d=int(u30),
            )
        return out

    def fuera_unknown_venta(self) -> int:
        """How many fuera sold lines of the period, of the rows the board keeps, have an unknown Venta with VAT
        (`fuera.gross_with_vat`: no legal rate to derive, S13/S14) -- 0 with canal=ml. ONE statement."""
        if self.canal == "ml":
            return 0
        f = self.f
        joined, fp = self._members("", narrow=True)
        lines = self._fuera_lines([day_bounds(f.date_from, f.date_to)], tp=False, keyed=False).subquery("fuera_lines")
        query = (
            select(func.count())
            .select_from(joined)
            .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
            .where(lines.c.gross.is_(None))
        )
        return int(self.db.execute(query).scalar() or 0)

    def fuera_facets(self) -> Tuple[List[str], List[str]]:
        """The empresa and vendedor options of the period's fuera lines (`fuera.fuera_options`, S15)."""
        f = self.f
        empresas, vendedores = fuera.fuera_options(
            self.fuera_scope, sqlite=self.sqlite, ranges=[day_bounds(f.date_from, f.date_to)]
        )
        return list(self.db.execute(empresas).scalars()), list(self.db.execute(vendedores).scalars())

    def fuera_empresa_documentos(self) -> Dict[str, int]:
        """The period's fuera documents per company (C3 `facets.empresa_documentos`)."""
        f = self.f
        query = fuera.fuera_empresa_documentos(
            self.fuera_scope, sqlite=self.sqlite, ranges=[day_bounds(f.date_from, f.date_to)]
        )
        return {empresa: int(n) for empresa, n in self.db.execute(query)}

    def fuera_vendedor_documentos(self) -> Dict[str, int]:
        """The period's fuera documents per salesperson (C5 `facets.vendedor_documentos`)."""
        f = self.f
        query = fuera.fuera_vendedor_documentos(
            self.fuera_scope, sqlite=self.sqlite, ranges=[day_bounds(f.date_from, f.date_to)]
        )
        return {vendedor: int(n) for vendedor, n in self.db.execute(query)}

    def fuera_por_vendedor(self) -> Tuple[List[VendedorResumen], VendedorResumen]:
        """ "Resumen por vendedor" (vpf-vendedores-multi L1/L2): the fuera lines of the period of the rows the board
        keeps, by salesperson, and their total, where a document and a customer count ONCE (a customer who bought from
        two salespeople is one customer overall). Two statements."""
        f = self.f
        joined, fp = self._members("", narrow=True)
        lines = fuera.fuera_vendedor_lines(
            self.fuera_scope, sqlite=self.sqlite, ranges=[day_bounds(f.date_from, f.date_to)]
        ).subquery("fuera_vendedor_lines")
        kept = (
            select(*lines.c)
            .select_from(joined)
            .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
            .subquery("fuera_vendedor_kept")
        )
        columns = (
            func.count(func.distinct(kept.c.operacion_id)).label("operaciones"),
            func.coalesce(func.sum(kept.c.qty), 0).label("unidades"),
            func.count(func.distinct(kept.c.cliente)).label("clientes"),
            func.count(func.distinct(case((kept.c.consumidor_final, kept.c.operacion_id)))).label("cf"),
            *(
                func.coalesce(func.sum(kept.c[name]), 0).label(name)
                for name in ("venta_sin_iva", "gross", "costo", "margin")
            ),
        )

        def shaped(vendedor: Optional[str], r: Any) -> VendedorResumen:
            return VendedorResumen(
                vendedor=vendedor,
                operaciones=int(r.operaciones),
                unidades=Decimal(str(r.unidades)),
                clientes=int(r.clientes),
                consumidor_final_operaciones=int(r.cf),
                ventas_sin_iva=cents(r.venta_sin_iva),
                ventas_con_iva=cents(r.gross),
                costo=cents(r.costo),
                total_gauss=cents(r.margin),
            )

        rows = self.db.execute(select(kept.c.vendedor, *columns).group_by(kept.c.vendedor).order_by(kept.c.vendedor))
        total = self.db.execute(select(*columns)).one()
        return [shaped(r.vendedor, r) for r in rows], shaped(None, total)

    def _fuera_kept_lines(self, joined: Any, fp: Any, ranges: List[Any], name: str) -> Any:
        """The fuera lines of `ranges` of the rows the board keeps (`joined`/`fp`: `_members("", narrow=True)`)."""
        lines = fuera.fuera_vendedor_lines(self.fuera_scope, sqlite=self.sqlite, ranges=ranges).subquery(
            f"{name}_lines"
        )
        return (
            select(*lines.c)
            .select_from(joined)
            .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
            .subquery(name)
        )

    def fuera_por_cliente(self) -> Tuple[List[ClienteResumen], Optional[date], int]:
        """The "Clientes" view of Ventas por fuera (vpf-vendedores-multi PR2, Daniela D1; L5, L6, L9): one row per
        customer (`fuera.cliente_key`; consumidor final is none and is counted apart) of the fuera lines of the period
        of the rows the board keeps. Returns (credit notes, `Nc`) are negative, so the units and amounts are net of
        them; a purchase is a document that is not a credit note. History -- first and last purchase, purchases -- is
        over every loaded document of the same rows (product filters included), whatever the period. Also returns the
        first loaded document's day (the history's "desde") and the consumidor final documents of the period."""
        f = self.f
        joined, fp = self._members("", narrow=True)
        period = self._fuera_kept_lines(joined, fp, [day_bounds(f.date_from, f.date_to)], "fuera_clientes_kept")
        compra = period.c.tipo != fuera.NOTA_CREDITO
        nc = period.c.tipo == fuera.NOTA_CREDITO
        customer = period.c.cliente.isnot(None)
        totals = self.db.execute(
            select(
                period.c.cliente,
                func.max(period.c.cliente_nombre).label("nombre"),
                func.max(period.c.cliente_codigo).label("codigo"),
                func.coalesce(func.sum(period.c.qty), 0).label("unidades"),
                func.count(func.distinct(case((compra, period.c.operacion_id)))).label("compras"),
                func.coalesce(func.sum(case((nc, -period.c.qty), else_=0)), 0).label("dev_unidades"),
                func.coalesce(func.sum(case((nc, -period.c.venta_sin_iva), else_=0)), 0).label("dev_importe"),
                func.coalesce(func.sum(case((nc, -period.c.gross), else_=0)), 0).label("dev_importe_con_iva"),
                *(
                    func.coalesce(func.sum(period.c[name]), 0).label(name)
                    for name in ("venta_sin_iva", "gross", "costo", "margin")
                ),
            )
            .where(customer)
            .group_by(period.c.cliente)
        ).all()
        cf = self.db.execute(
            select(func.count(func.distinct(period.c.operacion_id))).where(period.c.consumidor_final)
        ).scalar()
        if not totals:
            return [], self._fuera_desde(), int(cf or 0)

        vendedores: Dict[str, List[str]] = {}
        for r in self.db.execute(
            select(period.c.cliente, period.c.vendedor).where(customer).distinct().order_by(period.c.vendedor)
        ):
            if r.vendedor:
                vendedores.setdefault(r.cliente, []).append(r.vendedor)

        # GBP's sale condition of each purchase (`st_id` on its mirrored document, owner/gbs: not the PDF's text, so it
        # survives the switch to live GBP), newest first.
        cond = fuera.operacion_condicion(sqlite=self.sqlite)
        condiciones: Dict[str, List[str]] = {}
        for r in self.db.execute(
            select(period.c.cliente, cond.c.st_id, func.max(period.c.momento).label("ultimo"))
            .join(cond, cond.c.operacion_id == period.c.operacion_id)
            .where(customer, compra)
            .group_by(period.c.cliente, cond.c.st_id)
            .order_by(period.c.cliente, func.max(period.c.momento).desc(), cond.c.st_id)
        ):
            condiciones.setdefault(r.cliente, []).append(fuera.condicion_venta_label(r.st_id))

        P = ProductoERP.__table__.alias("fuera_cliente_producto")

        def top(column: Any) -> Dict[str, List[str]]:
            ranked: Dict[str, List[str]] = {}
            amount = func.sum(period.c.venta_sin_iva)
            for r in self.db.execute(
                select(period.c.cliente, column.label("nombre"), amount.label("venta"))
                .join(P, P.c.item_id == period.c.product)
                .where(customer, column.isnot(None))
                .group_by(period.c.cliente, column)
                .having(amount > 0)
                .order_by(period.c.cliente, amount.desc(), column)
            ):
                names = ranked.setdefault(r.cliente, [])
                if len(names) < 3:
                    names.append(r.nombre)
            return ranked

        marcas, rubros = top(P.c.marca), top(P.c.categoria)

        previous = self._fuera_kept_lines(joined, fp, [day_bounds(self.prev_from, self.prev_to)], "fuera_clientes_prev")
        prev = dict(
            self.db.execute(
                select(previous.c.cliente, func.coalesce(func.sum(previous.c.venta_sin_iva), 0))
                .where(previous.c.cliente.isnot(None))
                .group_by(previous.c.cliente)
            ).all()
        )
        # Every loaded document: the first one is older than any business day the board reads.
        history = self._fuera_kept_lines(
            joined, fp, [day_bounds(date(2000, 1, 1), date(2999, 12, 31))], "fuera_clientes_hist"
        )
        bought = and_(history.c.tipo != fuera.NOTA_CREDITO, history.c.cliente.isnot(None))
        historia = {
            r.cliente: r
            for r in self.db.execute(
                select(
                    history.c.cliente,
                    func.min(history.c.momento).label("primera"),
                    func.max(history.c.momento).label("ultima"),
                    func.count(func.distinct(history.c.operacion_id)).label("compras"),
                )
                .where(bought)
                .group_by(history.c.cliente)
            )
        }

        rows = []
        for r in totals:
            h = historia.get(r.cliente)
            rows.append(
                ClienteResumen(
                    cliente=r.cliente,
                    nombre=(r.nombre or "").strip(),
                    codigo=r.codigo,
                    vendedores=vendedores.get(r.cliente, []),
                    unidades=Decimal(str(r.unidades)),
                    compras=int(r.compras),
                    devoluciones_unidades=Decimal(str(r.dev_unidades)),
                    devoluciones_importe=cents(r.dev_importe),
                    devoluciones_importe_con_iva=cents(r.dev_importe_con_iva),
                    ventas_sin_iva=cents(r.venta_sin_iva),
                    ventas_con_iva=cents(r.gross),
                    costo=cents(r.costo),
                    total_gauss=cents(r.margin),
                    prev_ventas=cents(prev.get(r.cliente, 0)),
                    primera_compra=_moment_day(h.primera) if h else None,
                    ultima_compra=_moment_day(h.ultima) if h else None,
                    compras_historicas=int(h.compras) if h else 0,
                    condiciones=condiciones.get(r.cliente, []),
                    top_marcas=marcas.get(r.cliente, []),
                    top_rubros=rubros.get(r.cliente, []),
                )
            )
        return rows, self._fuera_desde(), int(cf or 0)

    def fuera_compras_cliente(self, cliente: str) -> List[CompraCliente]:
        """A customer's documents (`fuera.cliente_key`) of the period among the fuera lines of the rows the board keeps
        (Daniela D1: what it bought, how much and when), newest first, each with its products -- the lines of one
        article and brand together, units and Venta without and with VAT. A credit note is a return: negative."""
        f = self.f
        joined, fp = self._members("", narrow=True)
        period = self._fuera_kept_lines(joined, fp, [day_bounds(f.date_from, f.date_to)], "fuera_compras_kept")
        OP = fuera.VentaFueraOperacion.__table__
        P = ProductoERP.__table__.alias("fuera_compra_producto")
        result = self.db.execute(
            select(
                period.c.operacion_id,
                period.c.momento,
                period.c.tipo,
                period.c.vendedor,
                OP.c.letra,
                OP.c.punto_venta,
                OP.c.numero,
                period.c.articulo,
                P.c.marca,
                func.coalesce(func.sum(period.c.qty), 0).label("unidades"),
                func.coalesce(func.sum(period.c.venta_sin_iva), 0).label("sin_iva"),
                func.coalesce(func.sum(period.c.gross), 0).label("con_iva"),
            )
            .join(OP, OP.c.id == period.c.operacion_id)
            .outerjoin(P, P.c.item_id == period.c.product)
            .where(period.c.cliente == cliente, period.c.envio_vinculado.is_(False))
            .group_by(
                period.c.operacion_id,
                period.c.momento,
                period.c.tipo,
                period.c.vendedor,
                OP.c.letra,
                OP.c.punto_venta,
                OP.c.numero,
                period.c.articulo,
                P.c.marca,
            )
            .order_by(period.c.momento.desc(), period.c.operacion_id.desc(), period.c.articulo)
        )
        compras: Dict[int, CompraCliente] = {}
        for r in result:
            compra = compras.get(r.operacion_id)
            if compra is None:
                compra = compras[r.operacion_id] = CompraCliente(
                    operacion_id=r.operacion_id,
                    fecha=_moment_day(r.momento),
                    documento=f"{r.tipo} {r.letra} {r.punto_venta:04d}-{r.numero:08d}",
                    devolucion=r.tipo == fuera.NOTA_CREDITO,
                    vendedor=r.vendedor,
                    lineas=[],
                )
            compra.lineas.append(
                CompraLinea(
                    articulo=(r.articulo or "").strip(),
                    marca=r.marca,
                    unidades=Decimal(str(r.unidades)),
                    importe_sin_iva=cents(r.sin_iva),
                    importe_con_iva=cents(r.con_iva),
                )
            )
        return list(compras.values())

    def _fuera_desde(self) -> Optional[date]:
        """The business day of the first loaded fuera document: where the customers' history starts."""
        return self.db.execute(select(func.min(fuera.VentaFueraOperacion.__table__.c.fecha))).scalar()

    def fuera_kpis(self) -> FueraKpis:
        """The "Por fuera" KPI block (C3 `kpis.fuera`) over the fuera lines of the period of the rows the board keeps:
        their documents, by type, with their cheque surcharge (each document once); the "sin producto" lines and
        their Venta with VAT (the rows' Venta); Total Gauss and its cost on the cost basis NOT shown (`otro_costo`).
        Three statements, plus the freshness of the newest upload."""
        f = self.f
        joined, fp = self._members("", narrow=True)
        lines = fuera.fuera_kpi_lines(
            self.fuera_scope, sqlite=self.sqlite, ranges=[day_bounds(f.date_from, f.date_to)]
        ).subquery("fuera_kpi_lines")
        kept = (
            select(*lines.c)
            .select_from(joined)
            .join(lines, and_(lines.c.product == fp.c.product, lines.c.mla == fp.c.mla))
            .subquery("fuera_kept")
        )
        documentos = (
            select(kept.c.tipo, kept.c.letra, func.max(kept.c.recargo_financiero).label("recargo"))
            .group_by(kept.c.operacion_id, kept.c.tipo, kept.c.letra)
            .subquery("fuera_kept_docs")
        )
        por_tipo = self.db.execute(
            select(
                documentos.c.tipo, documentos.c.letra, func.count(), func.coalesce(func.sum(documentos.c.recargo), 0)
            )
            .group_by(documentos.c.tipo, documentos.c.letra)
            .order_by(documentos.c.tipo, documentos.c.letra)
        ).all()
        sums = (
            self.db.execute(
                select(
                    func.coalesce(func.sum(case((kept.c.sin_producto, 1), else_=0)), 0).label("sin_lineas"),
                    func.coalesce(func.sum(case((kept.c.sin_producto, kept.c.gross), else_=0)), 0).label("sin_monto"),
                    func.coalesce(func.sum(case((kept.c.sin_producto, kept.c.gross_net), else_=0)), 0).label(
                        "sin_monto_net"
                    ),
                    func.coalesce(func.sum(kept.c.otro_margin), 0).label("margin"),
                    func.coalesce(func.sum(kept.c.otro_mcosto), 0).label("costo"),
                )
            )
            .mappings()
            .one()
        )
        ultimo = self.db.execute(fuera.ultimo_pdf(self.fuera_scope)).first()
        return FueraKpis(
            comprobantes=sum(int(n) for _, _, n, _ in por_tipo),
            por_tipo=[(tipo, letra, int(n)) for tipo, letra, n, _ in por_tipo],
            recargo_cheque=cents(sum((Decimal(str(r or 0)) for *_, r in por_tipo), Decimal(0))),
            sin_producto_lineas=int(sums["sin_lineas"]),
            sin_producto_monto=cents(sums["sin_monto"]),
            sin_producto_monto_net=cents(sums["sin_monto_net"]),
            otro_costo=fuera.otro_costo(f.costo),
            otro_margin=cents(sums["margin"]),
            otro_costo_total=cents(sums["costo"]),
            ultimo_pdf=(
                None
                if ultimo is None
                else (as_aware(as_datetime(ultimo[0])).astimezone(timezone.utc), ultimo[1], ultimo[2])
            ),
        )

    def por_canal(self) -> Tuple[Dict[str, CanalSums], Dict[str, List[Decimal]]]:
        """canal=todo (C3 `kpis.por_canal`, `kpis.gross.series_por_canal`): the strip's units, Venta, Total Gauss and
        markup sums of the rows the board keeps, split by channel, and the daily Venta of each channel. Two
        statements."""
        f = self.f
        joined, fp = self._members("")
        es_fuera = fp.c.mla == fuera.FUERA_MLA
        totals = self.db.execute(
            select(
                es_fuera.label("fuera"),
                *(func.coalesce(func.sum(fp.c[name]), 0).label(name) for name in ("units", "gross", "tg", "mtg")),
                func.coalesce(func.sum(fp.c.costo), 0).label("costo"),
            )
            .select_from(joined)
            .group_by(es_fuera)
        ).mappings()
        sums = {name: CanalSums(0, Decimal(0), Decimal(0), Decimal(0), Decimal(0)) for name in ("ml", "fuera")}
        for t in totals:
            sums["fuera" if t["fuera"] else "ml"] = CanalSums(
                int(t["units"]), cents(t["gross"]), cents(t["tg"]), cents(t["mtg"]), cents(t["costo"])
            )
        joined, fp = self._members("", narrow=True)
        L = self.lines
        en_fuera = L.c.mla == fuera.FUERA_MLA
        days = (f.date_to - f.date_from).days + 1
        series = {name: [Decimal("0")] * days for name in ("ml", "fuera")}
        query = (
            select(L.c.day, en_fuera.label("fuera"), func.sum(L.c.gross).label("gross"))
            .select_from(joined)
            .join(L, and_(L.c.product == fp.c.product, L.c.mla == fp.c.mla))
            .where(L.c.day.between(self._day(f.date_from), self._day(f.date_to)))
            .group_by(L.c.day, en_fuera)
        )
        for s in self.db.execute(query).mappings():
            series["fuera" if s["fuera"] else "ml"][(as_date(s["day"]) - f.date_from).days] = cents(s["gross"])
        return sums, series

    def _ads_kpis(self) -> AdsKpis:
        """ONE statement. The unfiltered view sums every ad line of the period (the MLAs whose rows a sort or a
        page hides included); a filtered view sums the owner pairs of the rows it keeps, ads owned by nobody
        being zeroed already (`_pair_ads`)."""
        if self.ads_unattributed:
            A = self.ads_lines
            in_period = self._in_ads_period(A.c.day, self.f.date_from, self.f.date_to)
            names = ("cost", "contribution", "no_campaign", *ADS_METRICS)
            sums = [func.sum(case((in_period, A.c[name]), else_=0)) for name in names]
            nobody = self.t.c.product == NO_PRODUCT
            owned_by_nobody = select(func.coalesce(func.sum(self.t.c.ads_cost), 0)).where(nobody)
            nobody_api = select(func.coalesce(func.sum(self.t.c.ads_cost_api), 0)).where(nobody)
            query = select(*sums, owned_by_nobody.scalar_subquery(), nobody_api.scalar_subquery())
        else:
            members = self._member_table("")
            query = select(*(func.sum(members.c[name]) for name in ADS_PAIR_COLUMNS))
        cost_api, contribution, no_campaign, *metrics = (value or 0 for value in self.db.execute(query).one())
        sin_producto = sin_producto_api = Decimal(0)
        if self.ads_unattributed:
            # The two scalar subqueries close the select, in this order: owned_by_nobody, nobody_api.
            *metrics, sin_producto, sin_producto_api = metrics
            sin_producto, sin_producto_api = Decimal(str(sin_producto)), Decimal(str(sin_producto_api))
        by_name = dict(zip(ADS_METRICS, metrics))
        cost_api, contribution = Decimal(str(cost_api)), Decimal(str(contribution))
        # ML's gross cost stays the block's cost; what came off Total Gauss is net of the contributions (S9).
        cost_total = cents(ads_cost_net_of_iva(cost_api, ADS_SOURCE))
        subtracted = cents(ads_cost_net_of_iva(cost_api - contribution, ADS_SOURCE))
        account = self.account
        return AdsKpis(
            cost_total=cost_total,
            cost_api=cents(cost_api),
            prints=int(by_name["prints"]),
            clicks=int(by_name["clicks"]),
            direct_amount=cents(by_name["direct_amount"]),
            indirect_amount=cents(by_name["indirect_amount"]),
            direct_units=int(by_name["direct_units"]),
            indirect_units=int(by_name["indirect_units"]),
            organic_units=int(by_name["organic_units"]),
            organic_amount=cents(by_name["organic_amount"]),
            requested="todo" if self.f.restar_todo else "mla",
            applied="todo" if self.ads_all else "mla",
            subtracted_total=subtracted + (cents(account.display_net + account.brand) if self.ads_all else 0),
            contribution=cents(contribution),
            no_campaign=cents(Decimal(str(no_campaign))),
            net=subtracted,
            coverage=self._ads_coverage(),
            unattributed=(
                AdsUnattributed(
                    cents(sin_producto), account, subtracted=self.ads_all, sin_producto_api=sin_producto_api
                )
                if account is not None
                else None
            ),
        )

    def _ads_coverage(self) -> AdsCoverage:
        """The ledger's account of the period (`ml_ads.read.ads_coverage`: three small reads), narrowed to the
        sources this request subtracts: Product Ads always, Display and Brand Ads in position 2."""
        from app.services.ml_ads import read  # lazy: `read` reaches the publications view, which imports this module

        found = read.ads_coverage(self.db, self.f.date_from, self.f.date_to, today=self.today)
        wanted = (ADS_SOURCE, *ACCOUNT_SOURCES) if self.ads_all else (ADS_SOURCE,)
        return AdsCoverage(
            available=found.data_through is not None,
            data_through=found.data_through,
            missing_days=[d for d in found.missing_days if d.source in wanted],
            mismatch_days=[d for d in found.mismatch_days if d.source in wanted],
        )

    def _member_table(self, skip: str) -> Any:
        """The pairs (with the attributes the chips read) of the rows that
        survive every filter but `skip`, materialized once per distinct way of
        reading them -- like `_row_table`, an unfiltered axis shares the table.
        The keys are a semi-join INSIDE the statement: joining a keys CTE to
        the pairs afterwards let the planner (it sees one row for a filtered
        pair set) nest loops over it: 2.8 million comparisons for 3.000 pairs."""
        key = (skip, self._in_scope)
        if key not in self._member_tables:
            fp = self.filtered_pairs(skip)
            rows = self.rows(skip_pair_axis=skip)
            carried = MEMBER_COLUMNS + (ADS_PAIR_COLUMNS if self.ads else ())
            source = select(fp.c.rk, *(fp.c[name] for name in carried)).where(fp.c.rk.in_(select(rows.c.rk)))
            self._member_tables[key] = self._materialize(
                self._next_table("board_members"),
                source,
                analyze=MEMBER_STATS if self.canal == "ml" else FUERA_MEMBER_STATS,
            )
        return self._member_tables[key]

    def _members(self, skip: str, narrow: bool = False):
        """The pairs (with their attributes) of the rows that survive every
        filter but `skip`, as `(join, pairs)`. `narrow` (the chips, the option
        lists, the KPI series: they read `MEMBER_COLUMNS` only) reads the
        request's materialized member table; otherwise every pair column, as a
        MATERIALIZED CTE (inlined, the planner under-estimates a filtered pair
        set and nests loops over it: 0.7 s for one chip count)."""
        if narrow:
            table_ = self._member_table(skip if self._axis_active(skip) else "")
            return table_, table_
        fp = self.filtered_pairs(skip)
        rows = self.rows(skip_pair_axis=skip)
        pairs = (
            select(fp)
            .where(fp.c.rk.in_(select(rows.c.rk)))
            .cte(f"members_{skip or 'all'}")
            .prefix_with("MATERIALIZED", dialect="postgresql")
        )
        return pairs, pairs

    def facets(self) -> Facets:
        """Every chip count, each with its OWN axis cleared: a fixed set of
        statements (stores, "Todas", status, type, alerts, stock and ageing,
        the product lists) over the request's materialized rows and members.
        An axis with a filter reads the pairs differently and so adds its own
        rows and members tables (CREATE + ANALYZE each); the rest share the
        unfiltered ones."""
        stores, stores_total, stores_with_rows = self._store_operations()

        joined, fp = self._members("pub_status", narrow=True)
        pub_status = {
            str(st): int(n)
            for st, n in self.db.execute(
                select(fp.c.status, func.count(func.distinct(fp.c.rk)))
                .select_from(joined)
                .where(fp.c.status.isnot(None))
                .group_by(fp.c.status)
            )
        }

        joined, fp = self._members("pub_type", narrow=True)
        type_conds = {
            "clasica": fp.c.listing_type == "clasica",
            "premium": fp.c.listing_type == "premium",
            "catalogo": fp.c.is_catalog == True,  # noqa: E712 -- untyped temp-table column
            "full": fp.c.is_full == True,  # noqa: E712
        }
        type_row = (
            self.db.execute(
                select(
                    *(
                        func.count(func.distinct(case((cond, fp.c.rk), else_=None))).label(name)
                        for name, cond in type_conds.items()
                    )
                ).select_from(joined)
            )
            .mappings()
            .one()
        )
        pub_type = {name: int(type_row[name] or 0) for name in type_conds if type_row[name]}

        rows = self.rows(skip_row_axes=("alerts",))
        alert_row = (
            self.db.execute(
                select(*(func.coalesce(func.sum(rows.c[f"a_{name}"]), 0).label(name) for name in self.alert_names))
            )
            .mappings()
            .one()
        )
        alerts = {name: int(alert_row[name]) for name in self.alert_names}

        # The row chip groups (stock, ageing) in ONE statement: the rows with
        # BOTH axes cleared, each group counting only the rows that pass the
        # OTHER group's chips -- so each ignores its own axis and sees the rest.
        rows = self.rows(skip_row_axes=("stock", "ageing"))
        stock_pass = and_(true(), *self._stock_axis(rows.c))
        ageing_pass = and_(true(), *self._row_axis(rows.c.ageing_bucket, self.f.ageing, self.f.ageing_exclude))

        def count(bucket: Any, name: str, other_passes: Any) -> Any:
            return func.coalesce(func.sum(case((and_(bucket == name, other_passes), 1), else_=0)), 0)

        row_chips = (
            self.db.execute(
                select(
                    *(count(rows.c.stock_bucket, name, ageing_pass).label(f"s_{name}") for name in STOCK_BUCKETS),
                    *(count(rows.c.ageing_bucket, name, stock_pass).label(f"a_{name}") for name in AGEING_BUCKETS),
                    *(
                        [
                            count(self._within(rows.c.product, self.f.stocked, Integer), True, ageing_pass).label(
                                "stocked"
                            )
                        ]
                        if self.f.stocked is not None
                        else []
                    ),
                )
            )
            .mappings()
            .one()
        )
        stock = {name: int(row_chips[f"s_{name}"]) for name in STOCK_BUCKETS}
        if self.f.stocked is not None:
            stock[STOCK_ANYWHERE] = int(row_chips["stocked"])
        ageing = {name: int(row_chips[f"a_{name}"]) for name in AGEING_BUCKETS}
        return Facets(
            stores=stores,
            stores_total=stores_total,
            pub_status=pub_status,
            pub_type=pub_type,
            alerts=alerts,
            stock=stock,
            ageing=ageing,
            product=self._product_options(),
            stores_with_rows=stores_with_rows,
        )

    def _store_operations(self) -> Tuple[Dict[str, int], int, List[str]]:
        """The store chips: OPERATIONS of the period per store, "Todas" (every operation once), never rows -- and
        the stores that still hold ROWS under the same filters (`stores_with_rows`): a chip reading 0 operations
        there still selects rows, so the UI keeps it clickable.

        An operation is what Ventas ML counts in its own store chips -- a pack or a lone order accredited in the
        period, cancelled ones included -- read through Ventas ML's own scope (`build_scope`, its default switches
        all ON), so both screens agree on the same period. It counts in a store when one of its items belongs to a
        (product, MLA) pair of a row that survives every filter but the store one: the pair carries the store (the
        publication's CURRENT one, as everywhere on the board) and every other filter, the TP lock's MLA set
        included. An item with no frozen cost row has no product of its own (the board files its sale under
        "sin producto"): it matches by its MLA alone, so it counts wherever its publication does, as in Ventas ML.
        A pack spanning two stores counts in both, and once in "Todas"."""
        start, end = day_bounds(self.f.date_from, self.f.date_to)
        scope = build_scope(
            self.db,
            SalesFilter(
                date_range=(start, end),
                include_unknown=True,
                include_in_dispute=True,
                include_mixed=True,
                include_provisional=True,
                include_cancelled=True,
            ),
        )
        # The period's operations as a request temp table with statistics, read first: only THEIR items are
        # reached, through the orders' indexes. As a CTE the planner sized the accreditation aggregate at a few
        # hundred rows, or every order of history, and hashed every item ever sold (measured on the volume seed:
        # ~0.7 s inlined, ~0.22 s as a materialized CTE).
        operations = self._materialize(
            self._next_table("board_operations"),
            scope.store_facet_base.with_entities(
                MlOrdersOps.order_id.label("order_id"), scope.group_key.label("group_key")
            ).statement,
            analyze=("order_id",),
        )
        members, _ = self._members("stores", narrow=True)
        item, cost = aliased(MlOrderItemOps), aliased(MlOrderItemCosto)
        sold = (
            select(operations.c.group_key.label("group_key"), members.c.store_id.label("store_id"))
            .select_from(operations)
            .join(item, item.order_id == operations.c.order_id)
            .outerjoin(cost, frozen_cost_of_item(cost, item))
            .join(
                members,
                and_(
                    members.c.mla == item.item_id,
                    or_(cost.producto_item_id.is_(None), members.c.product == cost.producto_item_id),
                ),
            )
            .cte("store_operations")
            .prefix_with("MATERIALIZED", dialect="postgresql")
        )
        # ONE statement, told apart by `kind`: the per-store counts and "Todas" read the same materialized
        # operations; the stores holding rows read the (small) members table.
        bucket = func.coalesce(cast(sold.c.store_id, String), literal(NO_STORE))
        member_bucket = func.coalesce(cast(members.c.store_id, String), literal(NO_STORE))
        operations_count = func.count(func.distinct(sold.c.group_key))
        per_store = select(literal("store").label("kind"), bucket.label("bucket"), operations_count.label("n"))
        everything = select(literal("all"), cast(null(), String), operations_count)
        with_rows = select(literal("rows"), member_bucket, literal(0)).distinct()
        stores, total, stores_with_rows = {}, 0, []
        for kind, b, n in self.db.execute(union_all(per_store.group_by(bucket), everything, with_rows)):
            if kind == "all":
                total = int(n or 0)
            elif kind == "store":
                stores[str(b)] = int(n)
            else:
                stores_with_rows.append(str(b))
        return stores, total, sorted(stores_with_rows)

    def _product_options(self) -> ProductFacetOptions:
        """The four product lists: the distinct (marca, categoría,
        subcategoría) combinations of the rows that survive every NON-product
        filter, cascaded among themselves. One set-based statement over the
        materialized pairs; the rest is `product_facets`."""
        joined, fp = self._members(PRODUCT_AXIS, narrow=True)
        rows = product_combo_rows(self.db, select(fp.c.marca, fp.c.categoria, fp.c.subcategoria_id).select_from(joined))
        # Brands without stock are hidden unless excepted or, Métricas being a sales screen, sold in the period
        # and filters being viewed: the brands of those same members' pairs with units in the period, read from
        # the materialized pair table inside the visibility statement (ONE statement; the member table and every
        # row/totals statement stay as they were).
        pairs = self.filtered_pairs(PRODUCT_AXIS if self._axis_active(PRODUCT_AXIS) else "")
        sold = select(pairs.c.marca).where(pairs.c.units > 0, pairs.c.rk.in_(select(fp.c.rk)))
        f = self.f
        return product_facet_options(
            self.db,
            rows,
            ProductSelection(marcas=f.marcas, categorias=f.categorias, subcategorias=f.subcategorias, pms=f.pms),
            visibility=brand_visibility(self.db, sold_brands=sold),
        )


def refreshed_at(db: Session) -> Optional[datetime]:
    """When the sales were last brought up to date from Mercado Libre: the
    latest COMPLETE pass of the sweep or the activity drain -- the same
    source as Ventas ML's sync-status. `None` before any."""
    last = (
        db.query(func.max(MlOpsSyncCursor.last_success_at)).filter(MlOpsSyncCursor.name.in_(FRESHNESS_CURSORS)).scalar()
    )
    return as_aware(as_datetime(last))


__all__ = [
    "ALERTS",
    "SIN_COSTO_ALERT",
    "AGEING_ALERT_DAYS",
    "AGEING_BUCKETS",
    "AGEING_NO_REFERENCE",
    "Board",
    "BoardFilter",
    "COMPARE",
    "DIMENSIONS",
    "GROUP_BY",
    "GROUP_SORTS",
    "Kpis",
    "FILTER_FIELDS",
    "MARGIN_SORTS",
    "NAVIGATION_FIELDS",
    "NO_GROUP",
    "PUB_STATUSES",
    "PUB_TYPES",
    "Pub",
    "Row",
    "SORTS",
    "STOCK_BUCKETS",
    "markup_of",
    "now_utc",
    "previous_period",
    "refreshed_at",
    "today_business",
]
