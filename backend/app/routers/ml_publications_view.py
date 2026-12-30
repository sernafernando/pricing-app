"""Router: the Publicaciones management screen's reads (`/ml-publications/view/...`, design §3).

Thin on purpose: it parses the query, checks the permission, calls `services/ml_publications/view` and serializes.
No SQL here and no access to the product catalog (the base select in the view services is the one place that
joins it).

- "screen" is the screen's own permission, Productos' `productos.ver` OR `ml_ops.ver` (`PERMISOS_PUBLICACIONES_ML`,
  owner decision S12f 2026-10-28: PRICING and VENTAS read it as they read Productos).
- `GET /ml-publications/view/items` (screen): one row per MLA, filters, search, sorts, optional facets and
  the honest-state block. NO PM or sub-PM scoping: the screen is a management tool over every publication.
  With `ml_metricas.ver`, each row also carries `metrics`: Métricas ML's own publication row for it over the last 30
  business days (one Board per page) -- the 7/30-day units and their 90-day series, the gross revenue, the last sale
  and the ageing; Total Gauss, the real (sales-weighted) markup and its series only with `ml_metricas.ver_ganancia`.
  `sales_30d` (units, gross, markup) is the same row's 30-day figures, kept for screens that still read it.
- `GET /ml-publications/view/groups` (screen): the children of one node of the Agrupado tree, grouped by one of
  Métricas ML's dimensions (`dimension`, default `marca`: marca > categoria > subcategoria > producto > [familia]),
  with the same filters as `/items`; the publications of a leaf node come from `/items` with the node's `params`.
- `GET /ml-publications/view/products` (screen): the Producto view, one row per LINKED product (the
  publication -> product link; "Sin producto" = no link) over the MLAs the same filters select, its figures the sum of
  its publications' own (one Board, publication view, over the last 30 business days), sorted (`orden`/`dir`) and
  paged. Each row's `params` select exactly its `publications_count` publications in `/items`. Figures and figure
  sorts need `ml_metricas.ver`, the margin also `ml_metricas.ver_ganancia`. `sin_mla_count` counts Productos' "Sin
  MLA" products under the product filters (absent with a publication filter); `con_mla=false` lists them instead,
  refusing a publication filter (422), while the publication reads (`/items`, `/groups`, `/kpis`) select nothing.
- `GET /ml-publications/view/items/{item_id}` (screen): the Resumen of one publication, all its data; the cost of
  the product and the markup breakdown only with `ml_metricas.ver_ganancia`, `can_resync` from `ml_ops.gestionar`,
  `can_change_status` from `ml_publicaciones.pausar`.
- `GET /ml-publications/view/items/{item_id}/events` (screen): the publication's business events from
  `ml_item_events`, newest first, keyset-paged by an opaque cursor; an empty list while `events.enabled` is off.
- `GET /ml-publications/view/items/{item_id}/history` (screen): its `ml_change_log` rows (and those of its user
  product and family), one entry per row with the business fields apart from the technical ones.
- `GET /ml-publications/view/kpis` (screen AND `ml_metricas.ver`): Métricas ML's KPI strip over the MLAs the same
  filters select, for its own period (`periodo` 7/15/30/60/90 or `desde`/`hasta`, default the last 30 days) and
  `comparar_con`. The profit figures only with `ml_metricas.ver_ganancia` (omitted otherwise). No PM scoping.
- `GET /ml-publications/view/items/export` and `/products/export` (screen): the current view (same filters,
  sort, markup filters and permission checks as `/items` and `/products`, through the same dependencies) as a CSV
  streamed page by page, its keys fixed first and each later page read by key on its own session
  (`view/export.py`); every row, no cap. The Agrupado view has no export.
- `/items` also sorts by Métricas ML's figures (`orden` facturado_30d, unidades_7d, unidades_30d, with
  `ml_metricas.ver`; markup_30d and total_gauss_30d also with `ml_metricas.ver_ganancia`; 403 otherwise): the WHOLE
  filtered set ranked by the Board over the last 30 business days, then paged; no sales (or no cost) last.
- `GET /ml-publications/view/products/{item_id}/envio` (screen): the shipping costs a PM chooses the product's from
  (S7b): every active publication with its own cost and units sold in the period (`date_from`/`date_to`, default
  the last 30 days; the most sold flagged), `promedio`, `ponderado` (null without sales) and `max`, plus the stored
  choice, what it resolves to now and a `warning` when a chosen publication fell back to the MAX. 503
  (`envio_no_disponible`) when the mlwebhook costs cannot be read.
  The choice itself is written by `PUT /ml-publications/products/{item_id}/envio` (`ml_publications_envio.py`):
  this router only reads.
- A query over `statement_timeout` answers 503 with the error code `consulta_lenta` (never a partial page) and
  the connection is released. Errors use the app's envelope: `{"error": {"code", "message"}}`, plus `field` on a
  422 that names the offending query parameter. Nothing here calls Mercado Libre.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Callable, Literal, NamedTuple, Optional, Sequence

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.costos_tp import costos_tp_ask
from app.api.deps import get_current_user, require_algun_permiso, require_permiso
from app.core.constants import PERMISOS_PUBLICACIONES_ML
from app.core.database import get_background_db, get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.routers import ml_metricas
from app.schemas.costo_ppp import PppPayload
from app.schemas.costo_si import CostoSiPayload
from app.schemas.ml_publications_view import OpcionesEnvioResponse
from app.schemas.sell_in_out_producto import SellInOutProducto
from app.services import oc_pendiente, pm_scope
from app.services.costo_si import lote
from app.services.ml_daily_metrics import acceso_canal, board, fuera, kpi_strip
from app.services.ml_daily_metrics.periodo import resolve_period
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.ml_daily_metrics.sales import NO_PRODUCT
from app.services import envio_producto_eleccion as envio_producto
from app.services import envio_real_service
from app.services import ml_publication_colors as colors
from app.services.ml_publications import admin, settings_store
from app.services.ml_publications.view import (
    caps,
    detail,
    events_view,
    export,
    groups,
    history,
    kpis,
    listing,
    mejores_ofertas,
    products,
    real_so,
    row_metrics,
    stats,
    status_block,
    status_targets,
    stock_audit,
    variations,
)
from app.services.ml_publications.view.ads import AdsCostProvider, AdsStatus, get_ads_provider, resolve_ads
from app.services.ml_publications.view.filters import (
    FilterError,
    MarkupFilter,
    PublicationFilter,
    T,
    build_base_select,
    normalize_q,
    parse_ads_period,
    parse_filter,
    parse_markup_filter,
)
from app.services.ml_publications.view.costo_tp import CostosTp
from app.services.ml_publications.view.markup_service import AdsPlan, MarkupQuery
from app.services.ml_publications.view.metrics_sort import METRIC_SORTS, needs_margin
from app.services.ml_publications.view.timing import Timer
from app.services.ml_promotions_service import (
    KNOWN_PROMOTION_TYPES,
    fetch_mlas_by_promo_name,
    fetch_mlas_with_active_promo_type,
    fetch_mlas_with_candidate_only,
    fetch_mlas_with_candidate_only_for_types,
    fetch_mlas_with_started,
)
from app.services import ml_pxq_tiers_read_service
from app.services.ml_pxq_tiers_read_service import fetch_mlas_with_pxq_tiers
from app.services.permisos_service import PermisosService
from app.services.tplink_solo import TPLINK_SOLO, es_tplink_solo
from app.services.promo_filter_resolver import PromoResolverFns, resolve_promo_term, select_promo_resolver

PERMISO_VER = "ml_ops.ver"  # one of the screen's permissions (`PERMISOS_PUBLICACIONES_ML`), not the only one
PERMISO_GANANCIA = "ml_metricas.ver_ganancia"
OFFER_OF_PRODUCT = "oferta_por_producto"  # the `filter_query` param a Producto row's `params` carry with `con_oferta`
COLOR_OF_PRODUCT = "color_por_producto"  # the one they carry with `colores` / `sin_color`
PERMISO_METRICAS = "ml_metricas.ver"  # the KPI strip is Métricas' numbers: seeing them needs seeing Métricas
PERMISO_GESTIONAR = "ml_ops.gestionar"  # what lets the screen offer "Resincronizar"
PERMISO_AUDITORIA_STOCK = "ml_publicaciones.ver_auditoria_stock"  # the Auditoría de stock view
# Who may list publications (`/items`): the screen, or the Auditoría in Métricas ML opening a product's publications.
PERMISOS_ITEMS = [*PERMISOS_PUBLICACIONES_ML, PERMISO_AUDITORIA_STOCK]
PERMISO_PAUSAR = "ml_publicaciones.pausar"  # what lets the screen offer "Pausar" / "Activar"
# Choosing a product's shipping cost changes its prices' markups: the permission of Productos' main price edit
# (Productos.jsx `puedeEditarPrecioClasica`, one of `/precios/set-rapido`'s PERMISOS_EDITAR_PRODUCTOS).
ENVIO_NO_DISPONIBLE = "envio_no_disponible"
QUERY_CANCELED = "57014"  # Postgres' SQLSTATE for statement_timeout
logger = logging.getLogger(__name__)

SLOW_QUERY_CODE = "consulta_lenta"

router = APIRouter(prefix="/ml-publications/view", tags=["ML Publications View"])


def get_view_db(db: Session = Depends(get_db)) -> Session:
    """The session the store tables are read through: the request's own (same database as the permission check).
    A separate dependency only so a test can point the store tables elsewhere."""
    return db


def get_status_provider() -> Callable[[], dict[str, Any]]:
    """The honest-state block, from the process-wide cached report (a seam for tests)."""
    return status_block.REPORT.get


# ── Schemas ──────────────────────────────────────────────────────


class PriceOut(BaseModel):
    """Amounts are display values (`Numeric(16, 2)`, exact as a float); the markup is computed on the server (P6),
    never by the screen from these numbers."""

    amount: Optional[float] = None
    source: Optional[str] = None
    regular_amount: Optional[float] = None
    promotion_type: Optional[str] = None
    campaign: Optional[str] = None
    # ERP list for this MLA (Clásica / cuotas), not ML listing_type_id.
    pricelist_id: Optional[int] = None
    lista_nombre: Optional[str] = None


class StockOut(BaseModel):
    available: Optional[int] = None
    full: Optional[int] = None
    own: Optional[int] = None
    as_of: Optional[datetime] = None


class ErpStockOut(BaseModel):
    """The linked product's ERP stock (depósito 1, as Productos shows it), never merged with the ML `stock`;
    `quantity` is null when the row has no linked product (unknown, not zero)."""

    quantity: Optional[int] = None


class ItemCostOut(BaseModel):
    """The linked product's cost in its own currency, as the panel shows it."""

    amount: Optional[float] = None
    currency: Optional[str] = None


class LinkOut(BaseModel):
    state: str
    producto_item_id: Optional[int] = None
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None


class SkuDivergenceOut(BaseModel):
    """The publication's seller SKU disagrees with its linked product: it names another product (`otro_producto`,
    that product here) or no single product (`sin_coincidencia`, no product)."""

    kind: str
    producto_item_id: int | None = None
    codigo: str | None = None
    descripcion: str | None = None


class AdsRowOut(BaseModel):
    """Ads of one publication over the request's period: `state` is `ok`, `sin_costo` (nothing to subtract) or
    `ads_sin_ventas` (cost but no units sold: the amount is shown, there is no per-unit cost to apply)."""

    state: str
    amount: Optional[float] = None
    units: int
    per_unit: Optional[float] = None


class MarkupOut(BaseModel):
    """Markup of a publication, in percent: the range over its variations (`min == max` when they agree), the
    worst variation (what sorting uses), whether ANY variation is negative, why it has no value (`reason`) and how
    many variations could not be priced (`partial`). With Ads applied, the figures already include it and `ads`
    says how. Only for users with `ml_metricas.ver_ganancia`."""

    min: Optional[float] = None
    max: Optional[float] = None
    worst: Optional[float] = None
    any_negative: bool
    reason: str
    partial: int
    ads: Optional[AdsRowOut] = None


class SisoMarkupOut(BaseModel):
    """Markup c/ SISO of a publication (pubml-markup-siso S1): its units at today's price with the sell in / sell out
    the panel's Resumen gives them (store-scoped), summarized as `MarkupOut` (range, worst variation). A unit where
    neither applies keeps its plain markup (before Ads); `pending` counts the units whose sell in / sell out could
    not be priced (a missing rate or base: "Pendiente"), `applies` whether any unit has one. Only with
    `ml_metricas.ver_ganancia`."""

    min: Optional[float] = None
    max: Optional[float] = None
    worst: Optional[float] = None
    pending: int
    applies: bool


class MarkupStatsOut(BaseModel):
    computed: int
    null_by_reason: dict[str, int]
    ms: float


class AdsOut(BaseModel):
    """Whether Ads cost data exists (`available`), whether this request asked to subtract it (`requested`) and
    whether it was (`applied`). The period the client sent is echoed either way.
    Only for users with `ml_metricas.ver_ganancia`."""

    available: bool
    reason: str
    requested: bool
    applied: bool
    date_from: Optional[date] = None
    date_to: Optional[date] = None


class Sales30dOut(BaseModel):
    """Units and gross revenue of the publication over the last 30 business days (Métricas ML's base; zero without
    sales). `markup` is the real markup of those sales (sum of the markup numerator over sum of the cost, as the
    board computes it; null without cost or sales), present only with `ml_metricas.ver_ganancia`."""

    units: int
    gross: float
    markup: Optional[float] = None


class StockEnvioWindowOut(BaseModel):
    """A window's units by where they shipped from (auditoria-stock-niveles S3): `full` the units of orders shipped
    by ML Full (the Board's `modo_logistico_expr` = `fulfillment`), `erp` the rest, so `erp + full` is the window's
    total; `sin_envio` the ERP units with no shipping data."""

    erp: int
    full: int
    sin_envio: int


class MetricsOut(BaseModel):
    """Métricas ML's figures of the publication, from the Board's publication row over the last 30 business days
    (the numbers the Métricas screen shows for it): units of the last 7 and 30 days with their 90-day daily series,
    the gross revenue, the last sale ever and the ageing in days. Total Gauss, the real markup (sum of the markup
    numerator over sum of the cost; null without cost), its change in points against the previous 30 days and its
    90-day daily series are present only with `ml_metricas.ver_ganancia`."""

    units_7d: int
    units_30d: int
    unidades_periodo: Optional[int] = None  # the units over the request's period (date_from..date_to)
    series_units_90d: list[int]
    gross_30d: float
    last_sale_at: Optional[datetime] = None
    ageing_days: Optional[int] = None
    total_gauss_30d: Optional[float] = None
    markup_30d: Optional[float] = None
    markup_delta_pp: Optional[float] = None
    series_markup_90d: Optional[list[Optional[float]]] = None
    # with `desglose_envio` (auditoria-stock-niveles S3): "7d" / "30d" -> its units by ERP and Full
    envio: Optional[dict[str, StockEnvioWindowOut]] = None
    # Real 30D c/ SO (D1, `real_so.markup_so`: the sell out added to the profit over the plain cost, the Board's sell
    # in never read); null where no sold line has a sell out (never a copy of `markup_30d`); ver_ganancia only
    markup_sell_30d: Optional[float] = None


class LastEventOut(BaseModel):
    event_type: str
    observed_at: datetime


class CostoTpOut(BaseModel):
    """Today's Costo TP of a TP store publication's product ("Costos TP" on), the cost its markups use: the amount in
    its currency, or why there is none (`sin_costo`: the product has no Costo TP; `no_leido`: it could not be read;
    `por_variacion`: its variations are of several products, each with its own; `sin_producto`: not linked).
    `es_lista_gbp`: GBP's list cost stands in for a product never on the TP-Link list."""

    estado: Literal["ok", "sin_costo", "no_leido", "por_variacion", "sin_producto"]
    amount: Optional[float] = None
    currency: Optional[str] = None
    tipo_cambio: Optional[float] = None
    costo_ars: Optional[float] = None
    es_lista_gbp: bool = False


class ItemRowOut(BaseModel):
    item_id: str
    # The row's effective color (Productos' team layers, `equipo_id`): the publication's own, otherwise its linked
    # product's; present only when set (services/ml_publication_colors.py). Painted on its own, the two parts apart.
    color_marcado: Optional[str] = None
    color_hint_global: Optional[str] = None
    color_hint_equipo_inicial: Optional[str] = None
    color_propio: Optional[str] = None
    color_producto: Optional[str] = None
    color_hint_global_propio: Optional[str] = None
    color_hint_global_producto: Optional[str] = None
    title: Optional[str] = None
    thumbnail: Optional[str] = None
    permalink: Optional[str] = None
    status: Optional[str] = None
    sub_status: list[str]
    listing_type_id: Optional[str] = None
    # clasica | clasica_cofinanciada | cuotas_3 | cuotas_6 | cuotas_9 | cuotas_12, else ML's raw listing type
    listing_kind: Optional[str] = None
    catalog_listing: Optional[bool] = None
    # ML's catalog product (MLA…) the listing belongs to; Alt+K opens its sellers list (/p/{id}/s) in the side panel
    catalog_product_id: Optional[str] = None
    logistic_type: Optional[str] = None
    is_full: bool
    official_store_id: Optional[int] = None
    store_label: Optional[str] = None
    ml_brand: Optional[str] = None
    family_id: Optional[int] = None
    family_name: Optional[str] = None
    user_product_id: Optional[str] = None
    seller_sku: Optional[str] = None  # SELLER_SKU attribute, else seller_custom_field (the link rule's key)
    variations_count: int
    gone: bool
    gone_at: Optional[datetime] = None
    price: PriceOut
    hay_mejores_ofertas: bool = False
    hay_mejores_excluido: bool = False
    # A started (applied) promotion, as the Con / Sin promo aplicada filter reads it; absent when the mlwebhook
    # database cannot be read (unknown, never a false "Sin").
    promo_aplicada: Optional[bool] = None
    stock: StockOut
    erp_stock: ErpStockOut
    stock_total: Optional[int] = None  # ERP + Full; null only when both are unknown
    link: LinkOut
    sku_divergence: SkuDivergenceOut | None = None  # only when the SKU disagrees with the linked product
    last_activity_at: Optional[datetime] = None
    last_event: Optional[LastEventOut] = None  # present only while events.enabled
    markup: Optional[MarkupOut] = None  # present only with ml_metricas.ver_ganancia
    # present only with ml_metricas.ver_ganancia; null when it could not be read
    markup_siso: Optional[SisoMarkupOut] = None
    costo: Optional[ItemCostOut] = None  # present only with ml_metricas.ver_ganancia; null without a product cost
    # only with "Costos TP" on (ver_ganancia) and on a TP store publication: the cost its markups use
    costo_tp: Optional[CostoTpOut] = None
    # the lines Productos draws under the cost (same gate as `costo`): null without a product or a PPP row / sell in
    ppp: Optional[PppPayload] = None
    costo_si: Optional[CostoSiPayload] = None  # the costo SI next to the list cost (same gate)
    sell_in_out: Optional[SellInOutProducto] = None
    sales_30d: Optional[Sales30dOut] = None  # present only with ml_metricas.ver
    metrics: Optional[MetricsOut] = None  # present only with ml_metricas.ver; null when Métricas has no row


class DataStateOut(BaseModel):
    """Why a column may read "—": the flags that are off, the resources the store does not collect, stale data."""

    available: bool
    reason: Optional[str] = None
    generated_at: Optional[datetime] = None
    store_empty: Optional[bool] = None
    kill_switch: Optional[bool] = None
    degraded: bool
    degradations: list[dict[str, Any]]
    sections_failed: list[str]


class MejoresOfertasCountResponse(BaseModel):
    """The PMs' top-bar badge: the caller's PM id (the `pms` filter's), `None` when the caller is no PM, and the
    total of their Publicaciones ML page `estado=active&hay_mejores_ofertas=1&pms=<pm_id>&tiendas=<tienda_id>`, where
    `tienda_id` is the main store the count is limited to (the link's `tiendas` filter)."""

    pm_id: Optional[int]
    count: int
    tienda_id: int


class MejoresOfertasPm(BaseModel):
    pm_id: int
    nombre: str
    count: int


class MejoresOfertasPorPmResponse(BaseModel):
    """The grouped notifier (S8): every active PM with their own badge's count, most first, and their sum. Every
    count is limited to the main store `tienda_id`, the `tiendas` filter of each PM's link."""

    pms: list[MejoresOfertasPm]
    total: int
    tienda_id: int


PERMISO_MEJORES_OFERTAS_PMS = "alertas.ver_mejores_ofertas_pms"


class ItemsResponse(BaseModel):
    items: list[ItemRowOut]
    total: int
    limit: int
    offset: int
    can_see_margin: bool
    events_enabled: bool
    data_state: DataStateOut
    facets: Optional[dict[str, Any]] = None
    markup_stats: Optional[MarkupStatsOut] = None  # present only with ml_metricas.ver_ganancia
    ads: Optional[AdsOut] = None  # present only with ml_metricas.ver_ganancia


class VariationAttributeOut(BaseModel):
    name: Optional[str] = None
    value: Optional[str] = None


class VariationLinkOut(BaseModel):
    """The product a sub-row is priced with: its own link, else the item-level one (`inherited`)."""

    state: str
    inherited: bool
    producto_item_id: Optional[int] = None
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None


class VariationCostOut(BaseModel):
    amount: Optional[float] = None
    currency: Optional[str] = None


class VariationMarkupOut(BaseModel):
    """Markup (percent) of one variation, after Ads when applied; `value` is null with its `reason` when it cannot
    be computed (never 0 for "unknown")."""

    value: Optional[float] = None
    reason: str


class VariationSisoOut(VariationMarkupOut):
    """The variation's markup with its sell out; `applies` (only with "Costos TP" on): whether it has one."""

    applies: Optional[bool] = None


class VariationOut(BaseModel):
    variation_id: int
    seller_sku: Optional[str] = None
    user_product_id: Optional[str] = None
    available_quantity: Optional[int] = None
    sold_quantity: Optional[int] = None
    attributes: list[VariationAttributeOut]
    link: VariationLinkOut
    costo: Optional[VariationCostOut] = None  # present only with ml_metricas.ver_ganancia
    markup: Optional[VariationMarkupOut] = None  # present only with ml_metricas.ver_ganancia
    costo_tp: Optional[CostoTpOut] = None  # as the row's: "Costos TP" on, a TP store publication
    # the variation's Markup actual c/ SISO (reason `siso_pendiente`: a missing rate or base); same gate
    markup_siso: Optional[VariationSisoOut] = None


class VariationsAdsOut(AdsOut):
    """The list's `ads` block plus, when Ads was applied, the publication's own figures: one cost spread per unit,
    the same on every sub-row."""

    publication: Optional[AdsRowOut] = None


class VariationsResponse(BaseModel):
    item_id: str
    can_see_margin: bool
    variations: list[VariationOut]
    ads: Optional[VariationsAdsOut] = None  # present only with ml_metricas.ver_ganancia


class StockLocationOut(BaseModel):
    type: str
    quantity: int


class ReplenishmentOut(BaseModel):
    """Full replenishment of the publication's user product; `status` is `ok`, `partial` (a 206: `content_missing`
    names what ML did not send), `not_found`, `error` or `never_fetched` (nothing stored yet: every figure is null).
    The whole block is null when the publication is not Full."""

    status: str
    content_missing: Optional[str] = None
    period: Optional[str] = None
    units_30d: Optional[int] = None
    gmv_30d: Optional[float] = None
    currency: Optional[str] = None
    units_7d: Optional[int] = None
    units_14d: Optional[int] = None
    units_21d: Optional[int] = None
    days_out_of_stock_21d: Optional[int] = None
    shipping_urgency: Optional[str] = None
    total_stock: Optional[int] = None
    minimum_distributable_stock: Optional[int] = None
    history_through: Optional[date] = None
    fetched_at: Optional[datetime] = None


class DetailLinkOut(BaseModel):
    """The link of one unit (`variation_id` 0 is the item level) and the product it points at (null when the link
    has none or the product vanished)."""

    variation_id: int
    state: str
    source: Optional[str] = None
    match_status: str
    producto_item_id: Optional[int] = None
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None
    matched_sku: Optional[str] = None
    sku_field: Optional[str] = None
    suggested_producto_item_id: Optional[int] = None
    suggestion_status: Optional[str] = None
    linked_at: Optional[datetime] = None
    note: Optional[str] = None


class DetailProductOut(BaseModel):
    """The product of the item-level link. `precios_lista` is by pricelist id (4 classic, 17/14/13/23 = 3/6/9/12
    installments). `costo`, `moneda_costo` and `iva` appear only with `ml_metricas.ver_ganancia`."""

    item_id: int
    codigo: Optional[str] = None
    descripcion: Optional[str] = None
    marca: Optional[str] = None
    categoria: Optional[str] = None
    subcategoria_id: Optional[int] = None
    subcategoria: Optional[str] = None
    stock: Optional[int] = None  # ERP stock (depósito 1), apart from the publication's ML stock
    precios_lista: dict[str, Optional[float]]
    costo: Optional[float] = None
    moneda_costo: Optional[str] = None
    iva: Optional[float] = None


class MarkupBreakdownOut(BaseModel):
    """How the markup of the publication's worst unit is made (`variation_id` null: the item-level unit): the price
    and where it comes from, the list that prices it and its installments, the commission (percent and amount), the
    shipping cost and its source, the net, the cost in pesos and the markup (percent). Only for users with
    `ml_metricas.ver_ganancia`; null when no unit could be priced (the row's `markup.reason` says why)."""

    variation_id: Optional[int] = None
    price: float
    price_source: str
    pricelist_id: int
    installments: Optional[int] = None
    comision_pct: float
    comision_total: float
    costo_envio: float
    envio_source: str
    limpio: float
    costo_ars: float
    costo: Optional[float] = None  # S10: the same cost in its own currency (`moneda_costo`), the one the panel shows
    moneda_costo: str = "ARS"
    tipo_cambio: Optional[float] = None  # the rate `costo_ars` used; null for ARS or a USD cost without a rate today
    markup: float


class FreshnessOut(BaseModel):
    """How fresh one stored resource is: `ok`, `not_found`, `error`, `gone` (the publication itself) or
    `never_fetched`."""

    resource: str
    state: str
    fetched_at: Optional[datetime] = None
    last_checked_at: Optional[datetime] = None
    http_status: Optional[int] = None


class ItemDetailResponse(BaseModel):
    """`row` is the list's row for this publication; `item` holds every `ml_items` column but the body (`raw`) and its
    hash; `extra` is the whitelisted part of the body (see `view/detail.py`). The variations are not here: they are
    `/items/{item_id}/variations`."""

    row: ItemRowOut
    item: dict[str, Any]
    extra: dict[str, Any]
    sub_status: list[str]
    tags: list[str]
    health: Optional[float] = None
    condition: Optional[str] = None
    date_created: Optional[datetime] = None
    ml_last_updated: Optional[datetime] = None
    fetched_at: Optional[datetime] = None
    stock_locations: Optional[list[StockLocationOut]] = None
    stock_as_of: Optional[datetime] = None
    replenishment: Optional[ReplenishmentOut] = None
    links: list[DetailLinkOut]
    product: Optional[DetailProductOut] = None
    markup_breakdown: Optional[MarkupBreakdownOut] = None  # present only with ml_metricas.ver_ganancia
    # Same gate: the sell in / sell out of the breakdown's unit, its markups under the key `publicacion` (T10).
    sell_in_out: Optional[SellInOutProducto] = None
    freshness: list[FreshnessOut]
    can_resync: bool
    can_change_status: bool


class OriginOut(BaseModel):
    """Who caused a change (`view/origin.py`): `nosotros` (one of our audit rows, `user_name` its user), `automatico`
    (ours, by no user), `ml` (ML's by nature) or `sin_registrar` (could be either; no audit row of ours)."""

    kind: Literal["nosotros", "automatico", "ml", "sin_registrar"]
    user_name: Optional[str] = None


class EventOut(BaseModel):
    """One business event of the publication; `label` is its Spanish name (a generic one for a type without its
    own), `old_value`/`new_value` what the rule that derived it recorded."""

    id: int
    event_type: str
    label: str
    observed_at: datetime
    promotion_type: Optional[str] = None
    price_kind: Optional[str] = None
    old_value: Any = None
    new_value: Any = None
    promotion_id: Optional[str] = None
    promotion_name: Optional[str] = None  # the promotion's name as ML gave it, when a stored row has it (events_view)
    payload: Optional[dict[str, Any]] = None  # the typed payload of the event type (events.py)
    status_label: Optional[str] = None  # promotion events: "Disponible para activar", "Aplicada", ...
    origin: OriginOut
    informational: bool  # an ML offer or suggestion that changed nothing applied


class EventsResponse(BaseModel):
    """`enabled` false (the store writes no events) comes with an empty list: nothing is shown that was not stored."""

    enabled: bool
    events: list[EventOut]
    next_cursor: Optional[str] = None


class HistoryChangeOut(BaseModel):
    """One changed field. `path` is the diff engine's (`price`, `tags[=cart_eligible]`,
    `locations[meli_facility].quantity`); `label_key` and the Spanish `label` are set on business
    lines only. `old`/`new` are null on the side that does not exist (a field that was added or removed)."""

    path: str
    label_key: Optional[str] = None
    label: Optional[str] = None
    old: Any = None
    new: Any = None


class HistoryRowOut(BaseModel):
    """One readable line: a Spanish `label`, `before`/`after` already formatted for display (never a dict or a
    list), `subject` when the label alone is not enough (a promotion's name, a day), `status_label` on promotion
    states. Technical lines come only with `tecnicos=true`."""

    path: str
    label: str
    subject: Optional[str] = None
    before: Optional[str] = None
    after: Optional[str] = None
    is_technical: bool
    status_label: Optional[str] = None


class HistoryEntryOut(BaseModel):
    """One change-log row: `kind` is `change`, `restored` or `gone`; the lines are one per changed field."""

    id: int
    observed_at: datetime
    resource_type: str
    kind: str
    business: list[HistoryChangeOut]
    technical: list[HistoryChangeOut]
    rows: list[HistoryRowOut]
    hidden_technical_count: int
    origin: OriginOut
    informational: bool  # ML's offers, suggestions and metrics: nothing applied changed


class HistoryResponse(BaseModel):
    entries: list[HistoryEntryOut]
    next_cursor: Optional[str] = None
    hidden_technical_count: int = 0  # technical lines of the page left out of `rows` ("Ocultos N cambios técnicos")


class GroupNodeOut(BaseModel):
    """One node of the tree. `count` is the `/items` total with `params` (the node's filters, ancestors included, to
    be put over the user's own); a `leaf` has publications as children. The product, family and item keys appear
    only on the nodes they describe."""

    kind: str
    # The linked product's row color (Productos' team layers, `equipo_id`); present only when set
    # (services/ml_publication_colors.py).
    color_marcado: Optional[str] = None
    color_hint_global: Optional[str] = None
    color_hint_equipo_inicial: Optional[str] = None
    key: str
    label: str
    count: int
    leaf: bool
    params: dict[str, str]
    producto_item_id: Optional[int] = None
    codigo: Optional[str] = None
    family_id: Optional[int] = None
    item_id: Optional[str] = None
    # present only with ml_metricas.ver_ganancia (owner decision 7: no average, no Ads sum on a node)
    negative_count: Optional[int] = None  # publications with ANY negative variation (= /items markup_neg total)
    markup_min: Optional[float] = None  # lowest unit markup of the node; null when no publication has a value
    markup_max: Optional[float] = None
    # the range of its publications' markup c/ SISO (`SisoMarkupOut`), same rule; same gate
    markup_siso_min: Optional[float] = None
    markup_siso_max: Optional[float] = None
    markup_siso_applies: Optional[bool] = None  # only with "Costos TP" on: whether any unit has a sell out
    # S6: the node's Tipo, Estado and Precio, over ALL its publications under the filters (`listing.Summary`)
    kind_counts: dict[str, int] = {}  # listing kind -> publications (one with no listing type is left out)
    status_counts: dict[str, int] = {}  # status token -> publications (`gone` for a deleted one)
    price_min: Optional[float] = None  # the shown price's range; null when no publication has a price
    price_max: Optional[float] = None


class GroupsResponse(BaseModel):
    dimension: str
    levels: list[str]  # the levels of the tree, top first (`familia` last when families are on)
    level: str
    path: list[str]
    nodes: list[GroupNodeOut]
    total: int
    limit: int
    offset: int
    familias: bool
    ads: Optional[AdsOut] = None  # present only with ml_metricas.ver_ganancia


class ProductRowOut(BaseModel):
    """One row of the Producto view: a linked product and its publications among the selected ones.
    `product_item_id` is null on the "Sin producto" row (no link); `params` select the row's publications in `/items`,
    exactly `publications_count` of them. `metrics` (a publication's shape, its figures the sum of the row's
    publications') needs `ml_metricas.ver`; null when none of its publications has Métricas figures."""

    key: str
    # The linked product's row color (Productos' team layers, `equipo_id`); present only when set
    # (services/ml_publication_colors.py).
    color_marcado: Optional[str] = None
    color_hint_global: Optional[str] = None
    color_hint_equipo_inicial: Optional[str] = None
    product_item_id: Optional[int] = None
    codigo: Optional[str] = None
    descripcion: str
    marca: Optional[str] = None
    publications_count: int
    # no publication left: it had some, all deleted; present only when so (never published: `publications_count` 0 alone)
    all_deleted: Optional[bool] = None
    stock: Optional[int] = None
    costo: Optional[ItemCostOut] = None  # present only with ml_metricas.ver_ganancia; null without a product cost
    ppp: Optional[PppPayload] = None  # the lines under the cost, as on a publication row (same gate)
    costo_si: Optional[CostoSiPayload] = None  # the costo SI next to the list cost (same gate)
    sell_in_out: Optional[SellInOutProducto] = None
    params: dict[str, str]
    metrics: Optional[MetricsOut] = None
    # Productos' wholesale quick view ("3 tramos · desde $37.800"): the deepest tier ladder of one of the product's
    # publications and the lowest tier price of any; present only when the product has tiers (fail-open).
    pxq_tramos: Optional[int] = None
    pxq_precio_desde: Optional[float] = None
    # D3d: units still pending on open purchase orders; present only when some are
    oc_pendiente: Optional[float] = None
    # S6: the row's Tipo, Estado and Precio, over ALL its publications under the filters (`listing.Summary`)
    kind_counts: dict[str, int] = {}  # listing kind -> publications (one with no listing type is left out)
    status_counts: dict[str, int] = {}  # status token -> publications (`gone` for a deleted one)
    price_min: Optional[float] = None  # the shown price's range; null when no publication has a price
    price_max: Optional[float] = None


class ProductsResponse(BaseModel):
    rows: list[ProductRowOut]
    total: int  # the product rows of the whole filtered set
    mla_count: int  # the publications the filter selects: the list's `total`
    limit: int
    offset: int
    orden: str
    dir: str
    can_see_margin: bool
    # Productos' "Sin MLA" card: the products the product filters keep that `con_mla=false` lists; absent
    # when a publication filter is on (it has nothing to ask of a product with no publication)
    sin_mla_count: Optional[int] = None


class KpiStripOut(BaseModel):
    """Métricas' KPI strip, figure for figure (`kpi_strip.BoardKpis`); the profit figures (`total_gauss`, `markup`)
    are absent, not null, without `ml_metricas.ver_ganancia`. The Board has no Ads figures, so neither has this."""

    units: kpi_strip.KpiUnits
    gross: kpi_strip.KpiMoney
    total_gauss: Optional[kpi_strip.KpiMoney] = None
    markup: Optional[kpi_strip.KpiMarkup] = None
    rows_with_sales: kpi_strip.KpiShare
    ageing: kpi_strip.KpiAgeing


class KpisResponse(BaseModel):
    period: kpi_strip.BoardPeriod
    kpis: KpiStripOut
    mla_count: int  # the publications the filter selects: the list's `total`, not the ones that sold
    can_see_margin: bool


class StockMoneyOut(BaseModel):
    """Units and what they are worth at cost (no VAT); a value is null when no unit has a known cost or rate."""

    unidades: int
    usd: Optional[float] = None
    ars: Optional[float] = None


class StockOrigenOut(BaseModel):
    """One source's Días de cobertura and Rotación (S4): its stock over its own sales. Sales without stock: 0 days
    and an infinite rotation (out of stock); null (and not infinite) only with no sale and no stock."""

    dias_cobertura: Optional[float] = None
    cobertura_infinita: bool = False
    rotacion: Optional[float] = None
    # sold with an average stock of 0 (out of stock): sold / 0 has no number, the view shows "∞"
    rotacion_infinita: bool = False


class StockPorOrigenOut(BaseModel):
    erp: StockOrigenOut
    full: StockOrigenOut


class StockAuditSalesOut(BaseModel):
    """A row's sales over the request's period (`date_from`..`date_to`, default the last 30 business days), its
    publications' Board rows summed (a variant's units in base units on its base row). The `_30d` names are kept:
    `facturado_30d`, Total Gauss and the markups are over the period; `unidades_7d` / `unidades_30d` are the windows
    ending on `date_to`; `unidades_periodo` the units over the period. Rotación figures always stand at today. Total
    Gauss and the markups (the Board's ratio of the sums; the `_sell_` ones with sell in / sell out applied, null
    where neither applies) are present only with `ml_metricas.ver_ganancia`."""

    unidades_7d: int
    unidades_30d: int
    unidades_periodo: Optional[int] = None  # the units over the request's period (date_from..date_to)
    facturado_30d: float
    total_gauss_30d: Optional[float] = None
    markup_30d: Optional[float] = None
    total_gauss_sell_30d: Optional[float] = None
    markup_sell_30d: Optional[float] = None
    # the 90-day trends: units (base units on a base row) and, with ver_ganancia, each day's units-weighted markup
    series_units_90d: list[int] = []
    series_markup_90d: Optional[list[Optional[float]]] = None
    # Rotación (rotacion S2), the Board's own figures: the latest sale of the row's publications, the days
    # since it, and the ageing (since that sale, or since the oldest publication started when none ever sold).
    ultima_venta: Optional[datetime] = None
    ultima_venta_dias: Optional[int] = None
    ageing_dias: Optional[int] = None
    # Días de cobertura: the stock now over the last 30 days' daily pace; null with `cobertura_infinita` (stock and
    # no sale: the view's "∞") or with neither stock nor sale ("—").
    dias_cobertura: Optional[float] = None
    cobertura_infinita: bool = False
    # Rotación (veces): units sold in 30 days over the average stock of the days photographed in the last 30
    # (`stock_promedio_dias` of them; 0 = no photo yet, `stock_promedio` is the stock now); null when that is 0.
    rotacion: Optional[float] = None
    stock_promedio: Optional[float] = None
    stock_promedio_dias: Optional[int] = None
    # the whole product's stock now and units sold in 30 days: the numbers of the two formulas (their tooltips)
    stock_actual: Optional[int] = None
    vendidas_30d: Optional[int] = None
    envio: Optional[dict[str, StockEnvioWindowOut]] = None  # S3: "7d" / "30d" -> its units by ERP and Full
    por_origen: Optional[StockPorOrigenOut] = None  # S4: coverage and rotation of ERP and of Full


class StockMarkupRangeOut(BaseModel):
    """The current list markup's range over a row's publications (as an Agrupado node shows it: never an average)."""

    min: float
    max: float


class StockPromoCountsOut(BaseModel):
    """A node's publications with (`con`) and without (`sin`) a started promotion (promos-fila S2)."""

    con: int
    sin: int


class StockAuditVariantOut(BaseModel):
    """A variant (`variante`: a notebook combo) or a pack (`pack`) under its base product: its own Full part only
    (its ERP stock is derived from the base, never shown). `full_unidades_base` is that part in base units."""

    key: str
    product_item_id: int
    tipo: str
    codigo: Optional[str] = None
    descripcion: str
    cantidad: float
    costo: Optional[float] = None
    moneda_costo: str
    costo_si: Optional[float] = None  # sell-in-costo-si: the cost the values use; None = unknown
    costo_si_moneda: Optional[str] = None
    full: StockMoneyOut
    full_unidades_base: int
    sin_costo: bool = False  # its Full has no cost: its values are unknown (L9)
    publications_count: int
    params: dict[str, str]
    ventas: Optional[StockAuditSalesOut] = None  # null without ml_metricas.ver
    kind_counts: dict[str, int] = {}  # listing kind -> its publications (Tipo)
    status_counts: dict[str, int] = {}  # status token -> its publications (Estado)
    promo_counts: Optional[StockPromoCountsOut] = None  # null when the promotions database could not be read
    markup_actual: Optional[StockMarkupRangeOut] = None  # present only with ml_metricas.ver_ganancia
    markup_siso: Optional[StockMarkupRangeOut] = None  # the markup c/ SISO's range; same gate


class StockGroupOut(BaseModel):
    """The brand and category a Marca / Categoría row stands for, as `grupo_marca` / `grupo_categoria` take them."""

    marca: Optional[str] = None
    categoria: Optional[str] = None


class StockAuditCategoryOut(BaseModel):
    """A category under its brand at the Marca level (auditoria-stock-niveles S1-S2): a group row's fields (see
    `StockAuditRowOut`), `grupo` naming both its brand and itself."""

    key: str
    tipo: str
    descripcion: str
    grupo: StockGroupOut
    productos: int
    productos_sin_costo: int
    erp: StockMoneyOut
    full: StockMoneyOut
    total: StockMoneyOut
    sin_costo: bool = False
    publications_count: int
    publicacion_activa: bool
    promo_aplicada: Optional[bool] = None
    ventas: Optional[StockAuditSalesOut] = None
    kind_counts: dict[str, int] = {}
    status_counts: dict[str, int] = {}
    promo_counts: Optional[StockPromoCountsOut] = None
    markup_actual: Optional[StockMarkupRangeOut] = None
    markup_siso: Optional[StockMarkupRangeOut] = None


class StockAuditRowOut(BaseModel):
    """A base product (`producto`) or a PC (`pc`): its ERP and Full stock and their total, its variants' Full
    included in `full`. `params` select its own publications in `/items`; each variant carries its own.

    At `nivel=marca|categoria` (auditoria-stock-niveles S1-S2) a row is a group (`tipo` `marca` / `categoria`): no
    product fields, its `grupo`, how many base rows it adds (`productos`, of them `productos_sin_costo` without cost:
    its values add the costed stock only, as the KPIs) and, a brand at the Marca level, its `categorias`."""

    key: str
    product_item_id: Optional[int] = None
    tipo: str
    codigo: Optional[str] = None
    descripcion: str
    marca: Optional[str] = None
    costo: Optional[float] = None
    moneda_costo: Optional[str] = None
    costo_si: Optional[float] = None  # sell-in-costo-si: the cost the values use; None = unknown
    costo_si_moneda: Optional[str] = None
    grupo: Optional[StockGroupOut] = None
    productos: Optional[int] = None
    productos_sin_costo: Optional[int] = None
    erp: StockMoneyOut
    full: StockMoneyOut
    total: StockMoneyOut
    # the ERP does not say this product's stock: its ERP units are unknown, never 0 (and the total's, without Full)
    erp_sin_dato: bool = False
    unlimited_stock: Optional[int] = None  # the number GBP has where it does not control the stock: never units
    stale_stock_at: Optional[datetime] = None  # a PC base's: its last known stock was read then, too long ago to show
    buildable: Optional[int] = None  # a PC built from parts: how many its parts' stock allows; in no unit nor value
    not_published: bool = False  # in the "Sin MLA" ban list and without a publication of its own (`stock_audit.Row`)
    not_for_sale: bool = False  # a PC's part, inactive or hidden by its category, listed for its stock (`Row`)
    production: bool = False  # of GBP's PRODUCCIÓN category, not for sale, listed for its stock (`Row`)
    banlisted: bool = False  # in the Banlist and without a publication of its own (`stock_audit.Row`)
    sin_costo: bool = False  # some of its stock (own, or a variant's Full) has no cost: values unknown (L9)
    publications_count: int
    publicacion_activa: bool
    promo_aplicada: Optional[bool] = None  # null when the promotions database could not be read
    params: Optional[dict[str, str]] = None
    ventas: Optional[StockAuditSalesOut] = None  # null without ml_metricas.ver
    # over its own and its variants' publications
    kind_counts: dict[str, int] = {}
    status_counts: dict[str, int] = {}
    promo_counts: Optional[StockPromoCountsOut] = None  # its own and its variants'; null without the promotions db
    markup_actual: Optional[StockMarkupRangeOut] = None  # present only with ml_metricas.ver_ganancia
    markup_siso: Optional[StockMarkupRangeOut] = None  # the markup c/ SISO's range; same gate
    variantes: list[StockAuditVariantOut] = []
    categorias: Optional[list[StockAuditCategoryOut]] = None  # a brand's, at the Marca level only


class StockAuditKpisOut(BaseModel):
    erp: StockMoneyOut
    full: StockMoneyOut
    total: StockMoneyOut
    productos: int
    productos_sin_publicacion_activa: int
    valor_sin_publicacion_activa: StockMoneyOut  # what their stock is worth (ERP + Full)
    # L9: rows with some stock without cost; the values above add only the stock with a cost
    productos_sin_costo: int = 0
    productos_con_promo_aplicada: Optional[int] = None  # null when the promotions database could not be read
    productos_sin_promo_aplicada: Optional[int] = None


class StockAuditPeriodOut(BaseModel):
    """The period the sales columns were read over (the request's, else the last 30 days up to today)."""

    date_from: date
    date_to: date


class StockAuditResponse(BaseModel):
    # with grupo_marca / grupo_categoria: the drilled brand's and category's names, as their rows show them
    grupo_nombres: Optional[StockGroupOut] = None
    rows: list[StockAuditRowOut]
    total: int
    limit: int
    offset: int
    orden: str
    dir: str
    can_see_sales: bool  # ml_metricas.ver: `ventas` on every row
    can_see_margin: bool  # ml_metricas.ver_ganancia: its Total Gauss and markups
    tipo_cambio: Optional[float] = None  # the BNA USD selling rate the ARS / USD values use
    tipo_cambio_fecha: Optional[date] = None
    periodo: Optional[StockAuditPeriodOut] = None
    kpis: StockAuditKpisOut
    find: Optional[ml_metricas.FindResponse] = None  # with `find`: the matches' positions (and no rows)


class StatsResponse(BaseModel):
    stats: dict[str, int]  # card -> linked products (`stats.compute`); the markup cards only with `can_see_margin`
    can_see_margin: bool


# ── Reads (ml_ops.ver) ───────────────────────────────────────────


def _timed_out(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "pgcode", None) == QUERY_CANCELED


def _unprocessable(exc: FilterError) -> Exception:
    error = api_error(status.HTTP_422_UNPROCESSABLE_CONTENT, ErrorCode.VALIDATION_ERROR, str(exc))
    error.detail["field"] = exc.field
    return error


def _database_error(exc: DBAPIError) -> Optional[Exception]:
    """The 503 a query over `statement_timeout` answers; `None` for any other database error (re-raised)."""
    if not _timed_out(exc):
        return None
    return api_error(status.HTTP_503_SERVICE_UNAVAILABLE, SLOW_QUERY_CODE, "La consulta tardó demasiado; reintentá.")


def _sin_mla_count_or_none(db: Session, f: PublicationFilter) -> Optional[int]:
    """The Sin MLA card's count, or None (the card shows it as unknown) when it goes over `statement_timeout`: an
    extra figure of the page never fails the rows already read. Any other database error is raised."""
    try:
        return products.sin_mla_count(db, f)
    except DBAPIError as exc:
        if not _timed_out(exc):
            raise
        logger.warning("ml_publications products: sin_mla_count over statement_timeout; answered without it")
        return None


def _attach_colors(
    auth_db: Session,
    layer: colors.ColorLayer,
    rows: list[dict[str, Any]],
    product_of: Callable[[dict[str, Any]], Any],
    item_of: Optional[Callable[[dict[str, Any]], Any]] = None,
) -> None:
    """The row colors, with the list's own answer to a read over `statement_timeout`: the same 503."""
    try:
        colors.attach_colors(auth_db, layer, rows, product_of, item_of)
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise


def _attach_oc_pendiente(db: Session, rows: list[dict[str, Any]]) -> None:
    """D3d: the units of each row's product still pending on open purchase orders ("va a ingresar"), only on the rows
    with something pending; one read for the page, fail-open (`oc_pendiente.oc_pendiente_por_item`)."""
    pendientes = oc_pendiente.oc_pendiente_por_item(db, [row["product_item_id"] for row in rows])
    for row in rows:
        if row["product_item_id"] in pendientes:
            row["oc_pendiente"] = float(pendientes[row["product_item_id"]])


def _attach_pxq(db: Session, rows: list[dict[str, Any]]) -> None:
    """Productos' PxQ quick view on each product row, over every publication linked to the product
    (`products.mlas_by_product`, whatever the filter shows): one tier read for the page. FAIL-OPEN like Productos: the
    list answers without the badge when mlwebhook does not."""
    item_ids = {row["product_item_id"] for row in rows if row["product_item_id"] is not None}
    if not item_ids:
        return
    try:
        listing.bound(db)  # the list's own `statement_timeout`: the page's rollback already ended its SET LOCAL
        mlas = products.mlas_by_product(db, sorted(item_ids))
    except DBAPIError as exc:  # over `statement_timeout`: the list's own controlled 503, as `_attach_colors`
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # read-only, as the page's own work
    if not mlas:
        return
    try:
        tiers = ml_pxq_tiers_read_service.fetch_pxq_tiers_by_mla(sorted(m for ms in mlas.values() for m in ms))
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Vista rápida PxQ no disponible en Publicaciones ML: %s", exc)
        return
    resumen = ml_pxq_tiers_read_service.resumen_por_producto(mlas, tiers)
    for row in rows:
        if row["product_item_id"] in resumen:
            row["pxq_tramos"] = resumen[row["product_item_id"]].tramos
            row["pxq_precio_desde"] = resumen[row["product_item_id"]].precio_desde


def filter_query(
    q: Optional[str] = Query(None, description="MLA id / digits (exact), else substring of title, SKU, product"),
    estado: Optional[str] = Query(None, description="csv of active,paused,closed,under_review,inactive,gone"),
    estado_excluir: Optional[str] = None,
    tiendas: Optional[str] = Query(None, description="csv of official_store_id, or `none`"),
    marcas: Optional[str] = Query(None, description="csv of brands; `__none__` = no brand"),
    categorias: Optional[str] = Query(None, description="csv of categories; `__none__` = no category"),
    subcategorias: Optional[str] = Query(None, description="csv of subcategory ids; `__none__` = none"),
    pms: Optional[str] = None,
    pm_grupo: Optional[str] = Query(None, description="one PM user id, or `__none__` (the PM node of the tree)"),
    familia: Optional[str] = None,
    producto: Optional[str] = Query(None, description="one product id (the publications of a tree node)"),
    sin_producto: Optional[bool] = Query(None, description="publications with no linked product (a tree node)"),
    tipo: Optional[str] = Query(None, description="csv of clasica,premium,catalogo,full"),
    tipo_excluir: Optional[str] = Query(None, description="csv of clasica,premium,catalogo,full to leave out"),
    vinculo: Optional[str] = Query(
        None, description="csv of auto,manual,sin_producto,conflicto,no_evaluado,sku_divergente"
    ),
    stock: Optional[str] = Query(
        None, description="csv of sin_stock,full_sin_stock,erp_sin_stock,erp_con_stock (propio_sin_stock: ignored)"
    ),
    evento: Optional[str] = Query(None, description="csv of event types; needs events.enabled"),
    evento_desde: Optional[str] = Query(None, description="24h, 7d or 30d"),
    # Productos' "Filtros de Presencia": the same params as `GET /productos`
    con_rebate: Optional[bool] = Query(
        None, description="the linked product takes part in rebate (false: it does not)"
    ),
    con_oferta: Optional[bool] = Query(None, description="the publication has a current mejor oferta"),
    con_web_transf: Optional[bool] = Query(None, description="the linked product takes part in web transferencia"),
    tn_con_descuento: Optional[bool] = Query(
        None, description="the product is in Tienda Nube with a promotional price"
    ),
    tn_sin_descuento: Optional[bool] = Query(None, description="the product is in Tienda Nube without one"),
    tn_no_publicado: Optional[bool] = Query(None, description="the product has ERP stock and is not in Tienda Nube"),
    out_of_cards: Optional[bool] = Query(None, description="the linked product is marked out of cards"),
    oferta_por_producto: Optional[bool] = Query(
        None, description="ask con_oferta of the product (any of its publications), as the Producto view does"
    ),
    color_por_producto: Optional[bool] = Query(
        None, description="ask `colores` of the product's color only, as the Producto view's rows do"
    ),
    con_precio: Optional[bool] = Query(None, description="the linked product has a list price (false: it has none)"),
    nuevos_ultimos_7_dias: Optional[bool] = Query(
        None, description="the linked product was synced from the ERP in the last 7 days"
    ),
    ingreso: Optional[str] = Query(
        None, description="D3d: the linked product's `nuevos` (first stock ever) or `reingresos` (back from 0) arrival"
    ),
    ingreso_dias: Optional[int] = Query(
        None, description="the `ingreso` period in days: 7 by default, clamped to 1-365 as in Productos"
    ),
    # Productos' markup filters, its stored markups of the linked product (ver_ganancia)
    markup_clasica_positivo: Optional[bool] = Query(None, description="markup clásica > 0 (false: < 0)"),
    markup_rebate_positivo: Optional[bool] = Query(None, description="markup rebate > 0 (false: < 0)"),
    markup_oferta_positivo: Optional[bool] = Query(None, description="markup oferta > 0 (false: < 0)"),
    markup_web_transf_positivo: Optional[bool] = Query(None, description="markup web transferencia > 0 (false: < 0)"),
    # Productos' audit filter: the linked product's `auditoria` rows
    audit_usuarios: Optional[str] = Query(None, description="csv of user ids who changed the product"),
    audit_tipos_accion: Optional[str] = Query(None, description="csv of audit kinds (GET /auditoria/tipos-accion)"),
    audit_fecha_desde: Optional[str] = Query(None, description="YYYY-MM-DD[ HH:MM], Buenos Aires time"),
    audit_fecha_hasta: Optional[str] = Query(
        None, description="YYYY-MM-DD[ HH:MM], Buenos Aires time; a date: all day"
    ),
    # Productos' promo filter and its "Con precios mayoristas" (MLA sets from the mlwebhook database)
    promo_tipos: Optional[str] = Query(None, description="csv of promotion types (SELLER_CAMPAIGN, DEAL, ...)"),
    promo_estado: Optional[str] = Query(None, description="disponible (default), aplicada or sin_aplicar"),
    con_promo_aplicada: Optional[bool] = Query(None, description="any promotion started (without promo_tipos)"),
    con_promo_sin_aplicar: Optional[bool] = Query(None, description="only candidate promotions (without promo_tipos)"),
    promo_aplicada: Optional[str] = Query(
        None, description="con: a started (applied) promotion; sin: none started, even with candidates"
    ),
    con_pxq: Optional[bool] = Query(None, description="the publication has wholesale (PxQ) tiers"),
    hay_mejores_ofertas: Optional[bool] = Query(
        None, description="true: candidate promo beats consumer MeLi price (modo poner precios)"
    ),
    hay_mejores_excluido: Optional[bool] = Query(
        None, description="true: publication opted out of hay_mejores until a PM re-includes it"
    ),
    colores: Optional[str] = Query(
        None, description="csv of Productos' colors and/or `sin_color`, on the layer of `equipo_id` (the global one)"
    ),
    equipo_id: Optional[int] = Query(None, description="color layer (Productos' teams); omitted = the global one"),
    con_mla: Optional[bool] = Query(
        None,
        description="false: the products never published, or with stock and all their publications deleted (Sin MLA,"
        " Producto view); true: the Producto view without its products that have no publication",
    ),
    estado_mla: Optional[str] = Query(
        None,
        description="Productos' Estado MLA: activa (a product with an active publication) or pausada (publications,"
        " none active)",
    ),
    # The caller and the application session, for the permission check of the markup filters (cached per request:
    # every endpoint already authenticates the same way).
    user: Usuario = Depends(get_current_user),
    auth_db: Session = Depends(get_db),
) -> PublicationFilter:
    """The filters every read of the screen shares (`/items` and `/groups`): one declaration, so a filter added here
    reaches both. A value outside its vocabulary is a 422 naming the parameter; a markup filter without
    `ml_metricas.ver_ganancia` is a 403, as every markup of this screen."""
    signs = (markup_clasica_positivo, markup_rebate_positivo, markup_oferta_positivo, markup_web_transf_positivo)
    if any(sign is not None for sign in signs) and not PermisosService(auth_db).tiene_permiso(user, PERMISO_GANANCIA):
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para filtrar por markup",
        )
    try:
        scope = _mla_scope(
            promo_tipos, promo_estado, con_promo_aplicada, con_promo_sin_aplicar, con_pxq, promo_aplicada
        )
        f = parse_filter(
            q=q,
            estado=estado,
            estado_excluir=estado_excluir,
            tiendas=tiendas,
            marcas=marcas,
            categorias=categorias,
            subcategorias=subcategorias,
            pms=pms,
            pm_grupo=pm_grupo,
            familia=familia,
            producto=producto,
            sin_producto=sin_producto,
            tipo=tipo,
            tipo_excluir=tipo_excluir,
            vinculo=vinculo,
            stock=stock,
            evento=evento,
            evento_desde=evento_desde,
            con_rebate=con_rebate,
            con_oferta=con_oferta,
            con_web_transf=con_web_transf,
            tn_con_descuento=tn_con_descuento,
            tn_sin_descuento=tn_sin_descuento,
            tn_no_publicado=tn_no_publicado,
            out_of_cards=out_of_cards,
            oferta_por_producto=oferta_por_producto,
            color_por_producto=color_por_producto,
            con_precio=con_precio,
            nuevos_ultimos_7_dias=nuevos_ultimos_7_dias,
            ingreso=ingreso,
            ingreso_dias=ingreso_dias,
            markup_clasica_positivo=markup_clasica_positivo,
            markup_rebate_positivo=markup_rebate_positivo,
            markup_oferta_positivo=markup_oferta_positivo,
            markup_web_transf_positivo=markup_web_transf_positivo,
            audit_usuarios=audit_usuarios,
            audit_tipos_accion=audit_tipos_accion,
            audit_fecha_desde=audit_fecha_desde,
            audit_fecha_hasta=audit_fecha_hasta,
            mla_scope=scope.scope,
            mla_exclude=scope.exclude,
            colores=colores,
            con_mla=con_mla,
            estado_mla=estado_mla,
            hay_mejores_ofertas=hay_mejores_ofertas if hay_mejores_ofertas is True else None,
            hay_mejores_excluido=hay_mejores_excluido if hay_mejores_excluido is True else None,
        )
        # The facets' promo axis leaves its own filter out, as every axis does: it needs the PxQ part alone.
        f = replace(_resolve_promo_search(f), pxq_scope=scope.pxq, promo_filter=scope.promo_filter)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    if not (f.colors or f.no_color):
        return f
    # The colors are the layer's (a team the user is not in is a 403, as everywhere): resolved once, here, so the
    # filter means the same products on every read it reaches.
    return colors.resolve_color_filter(auth_db, colors.resolve_layer(auth_db, user, equipo_id), f)


PROMO_STATES = ("disponible", "aplicada", "sin_aplicar")
PROMO_APLICADA = ("con", "sin")
FILTER_UNAVAILABLE_CODE = "filtro_no_disponible"


class MlaScope(NamedTuple):
    """The MLAs the promo and PxQ filters leave (`scope`), the PxQ ones alone (`pxq`), the ones "Sin promo aplicada"
    leaves out (`exclude`) and whether a promo filter is on."""

    scope: Optional[frozenset[str]]
    pxq: Optional[frozenset[str]]
    promo_filter: bool
    exclude: Optional[frozenset[str]] = None


def _mla_scope(
    promo_tipos: Optional[str],
    promo_estado: Optional[str],
    con_promo_aplicada: Optional[bool],
    con_promo_sin_aplicar: Optional[bool],
    con_pxq: Optional[bool],
    promo_aplicada: Optional[str] = None,
) -> MlaScope:
    """Productos' promo filter (the same `select_promo_resolver` dispatch) and its PxQ toggle as the MLAs that match,
    read from the mlwebhook database, ANDed (`scope`, `None` when neither is asked), with the PxQ part apart (`pxq`)
    for the facets' promo axis. The Con / Sin promo aplicada filter (`promo_aplicada`) reads the started promotions
    (the badge's set): `con` ANDs them into `scope`, `sin` leaves them out (`exclude`). A resolver that cannot answer
    is a 503: never the unfiltered list."""
    tipos = [t.strip() for t in (promo_tipos or "").split(",") if t.strip()]
    unknown = [t for t in tipos if t not in KNOWN_PROMOTION_TYPES]
    if unknown:
        raise FilterError(
            "promo_tipos", f"unknown value(s) {', '.join(unknown)}; known: {', '.join(sorted(KNOWN_PROMOTION_TYPES))}"
        )
    if promo_estado is not None and promo_estado not in PROMO_STATES:
        raise FilterError("promo_estado", f"unknown value {promo_estado}; known: {', '.join(PROMO_STATES)}")
    if promo_aplicada is not None and promo_aplicada not in PROMO_APLICADA:
        raise FilterError("promo_aplicada", f"unknown value {promo_aplicada}; known: {', '.join(PROMO_APLICADA)}")
    asked = []
    promo = select_promo_resolver(
        PromoResolverFns(
            active_promo_type=fetch_mlas_with_active_promo_type,
            started=fetch_mlas_with_started,
            candidate_only=fetch_mlas_with_candidate_only,
            candidate_only_for_types=fetch_mlas_with_candidate_only_for_types,
        ),
        tipos or None,
        promo_estado,
        con_promo_aplicada,
        con_promo_sin_aplicar,
    )
    if promo is not None:
        asked.append((*promo, "Filtro de promociones no disponible temporalmente"))
    if con_pxq:
        asked.append(
            (fetch_mlas_with_pxq_tiers, "Filtro PxQ", "Filtro de precios mayoristas no disponible temporalmente")
        )
    scope: Optional[frozenset[str]] = None
    pxq: Optional[frozenset[str]] = None
    for resolver, context, message in asked:
        found = _resolve_mlas(resolver, context, message)
        if resolver is fetch_mlas_with_pxq_tiers:
            pxq = found
        scope = found if scope is None else scope & found
    exclude: Optional[frozenset[str]] = None
    if promo_aplicada is not None:
        started = _resolve_mlas(
            fetch_mlas_with_started, "Filtro promo_aplicada", "Filtro de promo aplicada no disponible temporalmente"
        )
        if promo_aplicada == "con":
            scope = started if scope is None else scope & started
        else:
            exclude = started  # left out, never ANDed into the scope
    promo_filter = promo is not None or promo_aplicada is not None
    return MlaScope(scope=scope, pxq=pxq, promo_filter=promo_filter, exclude=exclude)


def _attach_promo_aplicada(items: list[dict[str, Any]]) -> None:
    """Each row's Promo aplicada badge: whether it is among the MLAs with a started promotion, read for the page's
    MLAs only (`mla_ids`; an empty page reads nothing, since no `mla_ids` would read the whole account). A database
    that cannot be read leaves the rows without the badge: the list still answers."""
    mlas = [item["item_id"] for item in items]
    if not mlas:
        return
    try:
        started = fetch_mlas_with_started(mla_ids=mlas)
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Badge de promo aplicada no disponible en Publicaciones ML: %s", exc)
        return
    for item in items:
        item["promo_aplicada"] = item["item_id"] in started


def _resolve_mlas(resolver: Callable[[], Any], context: str, message: str) -> frozenset[str]:
    """One MLA set read from the mlwebhook database; a reader that cannot answer is a 503 with `message`."""
    try:
        return frozenset(resolver())
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("%s no disponible: %s", context, exc)
        raise api_error(status.HTTP_503_SERVICE_UNAVAILABLE, FILTER_UNAVAILABLE_CODE, message) from exc


class _RecentSet:
    """A set read from another database, kept `ttl` seconds: the facets ask for it on every filter change, and a
    started promotion that shows up a minute late in a count is fine. Only an answer is kept, never a failure."""

    def __init__(self, ttl: float) -> None:
        self.ttl = ttl
        self.reset()

    def reset(self) -> None:
        self.value: Optional[frozenset[str]] = None
        self.at = 0.0

    def get(self, read: Callable[[], Any]) -> frozenset[str]:
        now = time.monotonic()
        if self.value is None or now - self.at >= self.ttl:
            self.value, self.at = frozenset(read()), now
        return self.value


STARTED_PROMOTIONS = _RecentSet(ttl=60)


def _started_promotions() -> Optional[frozenset[str]]:
    """The MLAs with a started promotion, for the facets' with / without promo counts: the very set the Con promo
    filter (`con_promo_aplicada`, `select_promo_resolver`'s `started`) lists, so a count is what its click shows --
    up to `STARTED_PROMOTIONS.ttl` behind it, since the filter reads them fresh and the count reuses them a minute.
    `None` (no such facet, the list still answers) when the mlwebhook database cannot be read."""
    try:
        return STARTED_PROMOTIONS.get(fetch_mlas_with_started)
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Conteo con/sin promo no disponible en Publicaciones ML: %s", exc)
        return None


def _resolve_promo_search(f: PublicationFilter) -> PublicationFilter:
    """A `promo:` search with its MLAs (`resolve_promo_term`, shared with Métricas ML). A resolver that cannot answer
    is a 503."""
    try:
        return replace(
            f,
            q=resolve_promo_term(
                f.q,
                by_type=fetch_mlas_with_active_promo_type,
                by_name=fetch_mlas_by_promo_name,
                known_types=KNOWN_PROMOTION_TYPES,
            ),
        )
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Operador promo: no disponible: %s", exc)
        raise api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            FILTER_UNAVAILABLE_CODE,
            "Búsqueda por promoción no disponible temporalmente",
        ) from exc


def _ads_status(provider: AdsCostProvider, requested: bool, first: Optional[date], last: Optional[date]) -> AdsStatus:
    """Whether Ads can and will be applied to this request. Subtracting Ads needs the period, but only when there
    is Ads data to subtract: while the provider is unavailable the request is ignored and reported."""
    status_ = resolve_ads(provider, requested=requested, date_from=first, date_to=last)
    if status_.available and status_.requested and not status_.applied:
        raise FilterError("ads_desde", "restar_publicidad needs ads_desde and ads_hasta")
    return status_


def _ads_plan(provider: AdsCostProvider, status_: AdsStatus) -> Optional[AdsPlan]:
    if not status_.applied or status_.date_from is None or status_.date_to is None:
        return None
    # The store only accepts a name of `ADS_MARKUP_FORMULAS` and reads anything else as the default
    # (`test_settings_store.py`), so `apply_ads` never meets an unknown formula from here.
    formula = settings_store.get_setting("view.ads_formula").value
    return AdsPlan(provider, formula, status_.date_from, status_.date_to)


def _metrics_out(row: board.Row, with_margin: bool) -> dict[str, Any]:
    """The Board row as Métricas ML serializes it (same rounding), the margin only for who may see it."""
    out: dict[str, Any] = {
        "units_7d": row.windows["7d"],
        "units_30d": row.windows["30d"],
        "unidades_periodo": row.units,
        "series_units_90d": row.series_units,
        "gross_30d": kpi_strip.round_money(row.gross),
        "last_sale_at": row.last_sale_at,
        "ageing_days": row.ageing_days,
    }
    if with_margin:
        out["total_gauss_30d"] = kpi_strip.round_money(row.tg)
        out["markup_30d"] = kpi_strip.round_pp(row.markup)
        out["markup_delta_pp"] = kpi_strip.round_pp(row.markup_delta)
        out["series_markup_90d"] = row.series_markup
        if row.sell_out_lineas is not None:  # the Board read the sell in / sell out (`sell_in_out=True`)
            out["markup_sell_30d"] = kpi_strip.round_pp(real_so.markup_so(row))  # D1: c/ SO
    return out


def _attach_metrics(
    items: list[dict[str, Any]],
    by_mla: dict[str, board.Row],
    with_margin: bool,
    now: Optional[dict[str, board.Row]] = None,
) -> None:
    """`metrics` (null without a Board row) and `sales_30d` (zero without sales) on every row of the page. `now`: the
    rows over the fixed window up to today, read apart when the period ends before it: the last sale and the ageing
    stay as of today, whatever the period."""
    for item in items:
        found = by_mla.get(item["item_id"])
        item["metrics"] = _metrics_out(found, with_margin) if found else None
        if now is not None and item["metrics"] is not None:
            current = now.get(item["item_id"])
            item["metrics"]["last_sale_at"] = current.last_sale_at if current else None
            item["metrics"]["ageing_days"] = current.ageing_days if current else None
        sales: dict[str, Any] = {
            "units": found.windows["30d"] if found else 0,
            "gross": kpi_strip.round_money(found.gross) if found else 0.0,
        }
        if with_margin:
            sales["markup"] = kpi_strip.round_pp(found.markup) if found else None
        item["sales_30d"] = sales


def _attach_envio(items: list[dict[str, Any]], splits: dict[str, board.ShippingSplit]) -> None:
    """`metrics.envio` on every row with metrics: its window units by Full and ERP (ERP = the window minus Full, so
    the two add up to `units_7d` / `units_30d`); a publication without a split is all ERP."""
    for item in items:
        metrics = item.get("metrics")
        if metrics is None:
            continue
        found = splits.get(item["item_id"]) or board.ShippingSplit()
        metrics["envio"] = {
            "7d": {"erp": metrics["units_7d"] - found.full_7d, "full": found.full_7d, "sin_envio": found.unknown_7d},
            "30d": {
                "erp": metrics["units_30d"] - found.full_30d,
                "full": found.full_30d,
                "sin_envio": found.unknown_30d,
            },
        }


def _ads_out(status_: AdsStatus) -> dict[str, Any]:
    out: dict[str, Any] = {
        "available": status_.available,
        "reason": status_.reason,
        "requested": status_.requested,
        "applied": status_.applied,
    }
    if status_.date_from is not None and status_.date_to is not None:
        out["date_from"], out["date_to"] = status_.date_from, status_.date_to
    return out


@dataclass(frozen=True)
class ItemsAsk:
    """What a publications request asks (`/items` and its export read it from the same dependency, so the two can
    never drift): what the caller may see, the sort, the markup filter and the Ads to apply."""

    can_see_margin: bool
    can_see_sales: bool
    sort: listing.Sort
    markup_filter: Optional[MarkupFilter] = None  # set only when the caller may see margins
    ads_status: Optional[AdsStatus] = None
    ads_plan: Optional[AdsPlan] = None
    costos_tp: Optional[CostosTp] = None  # the "Costos TP" tick, set only when on

    def markup(self, pricing_db: Session, ads: Optional[AdsPlan] = None) -> Optional[MarkupQuery]:
        """The markup query over `pricing_db` (None for a caller who may not see margins); `ads` replaces the plan."""
        if self.markup_filter is None:
            return None
        return MarkupQuery(pricing_db, self.markup_filter, ads if ads is not None else self.ads_plan, self.costos_tp)


def items_ask(
    # First: who may ask comes before what is asked. The routes using it check their own screen first.
    user: Usuario = Depends(require_algun_permiso(PERMISOS_ITEMS)),
    orden: Optional[str] = Query(
        None,
        description=(
            "actividad (default), precio, titulo, stock_full, stock_erp, stock_total (ERP + Full), actualizado, codigo, marca, "
            "tipo (Clásica, 3, 6, 9, 12 cuotas), costo and the list headers lista_clasica, lista_rebate, "
            "lista_oferta, lista_web (ver_ganancia), markup and markup_siso (Markup actual c/ SO; ver_ganancia); "
            "Métricas ML's figures over the whole filtered set (ml_metricas.ver): facturado_30d, "
            "unidades_7d, unidades_30d, markup_30d, markup_sell_30d (Markup real 30D c/ SO) and total_gauss_30d "
            "(the markups and Total Gauss also ver_ganancia). Several keys as csv "
            "(multi-column sort), any combination"
        ),
    ),
    direction: Optional[str] = Query(None, alias="dir", description="asc or desc; csv, one per `orden` key"),
    markup_neg: Optional[bool] = Query(None, description="ANY variation negative (ver_ganancia)"),
    markup_min: Optional[str] = Query(None, description="worst variation >= this percent (ver_ganancia)"),
    markup_max: Optional[str] = Query(None, description="worst variation <= this percent (ver_ganancia)"),
    restar_publicidad: Optional[bool] = Query(None, description="markup after Ads cost (ver_ganancia)"),
    ads_desde: Optional[str] = Query(
        None, description="first day of the Ads period, YYYY-MM-DD (ver_ganancia; ignored without it)"
    ),
    ads_hasta: Optional[str] = Query(
        None, description="last day of the Ads period, YYYY-MM-DD (ver_ganancia; ignored without it)"
    ),
    # The application session, for the permission check (see `get_items`).
    auth_db: Session = Depends(get_db),
    ads_provider: AdsCostProvider = Depends(get_ads_provider),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> ItemsAsk:
    """The permission checks (403) and the parsing (422) of a publications request's sort, markup and Ads."""
    permisos = PermisosService(auth_db)
    can_see_margin = permisos.tiene_permiso(user, PERMISO_GANANCIA)
    can_see_sales = permisos.tiene_permiso(user, PERMISO_METRICAS)
    # Every key of a multi-column sort is checked as a single sort would be (csv, trimmed, as the parser reads it).
    sort_names = [name for name in listing.csv_values(orden) if name]
    if any(name in METRIC_SORTS for name in sort_names) and not can_see_sales:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_METRICAS} para ordenar por las cifras de Métricas ML",
        )
    asks_for_margin = bool(
        markup_neg
        or restar_publicidad
        or (markup_min or "").strip()
        or (markup_max or "").strip()
        or any(
            name in listing.MARKUP_SORTS
            or name in listing.MARGIN_SORTS
            or (name in METRIC_SORTS and needs_margin(name))
            for name in sort_names
        )
    )  # blank values are absent parameters and the sort names are trimmed, here as in the parsers
    if not can_see_margin and asks_for_margin:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para ordenar o filtrar por markup",
        )
    try:
        sort = listing.parse_sort(orden, direction)
        if not can_see_margin:
            return ItemsAsk(can_see_margin, can_see_sales, sort)
        markup_filter = parse_markup_filter(markup_neg=markup_neg, markup_min=markup_min, markup_max=markup_max)
        ads_status = _ads_status(ads_provider, bool(restar_publicidad), *parse_ads_period(ads_desde, ads_hasta))
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    return ItemsAsk(
        can_see_margin, can_see_sales, sort, markup_filter, ads_status, _ads_plan(ads_provider, ads_status), costos_tp
    )


@dataclass(frozen=True)
class SalesPeriod:
    """The sales period of a stock audit or publications request.

    `applied` is always the one the Board reads (the request's, else the last 30 days up to today); `asked` is None
    when it is that default, so the service reads exactly what it always did."""

    applied: tuple[date, date]
    asked: Optional[tuple[date, date]]


def sales_periodo(
    date_from: Optional[str] = Query(None, description="YYYY-MM-DD, inclusive (default: 29 days before date_to)"),
    date_to: Optional[str] = Query(None, description="YYYY-MM-DD, inclusive (default: today)"),
) -> SalesPeriod:
    """The sales period of a stock audit request, validated as `GET /ml-metricas/board` does (same defaults, limits
    and 422 messages): the sales columns follow it, the stock never does."""
    desde, hasta = resolve_period(date_from, date_to)
    is_default = (desde, hasta) == row_metrics.window(board.today_business())
    return SalesPeriod((desde, hasta), None if is_default else (desde, hasta))


def _facet_counts(db: Session, f: PublicationFilter) -> dict[str, Any]:
    """The chip counts of `f` (`listing.facets`, the promo axis included) and the Marca / Subcategoría lists
    (pubml-filtros S2): what `/items?facets=true` and `/facets` answer alike. `f`'s PM pairs must be resolved."""
    return {
        **listing.facets(db, f, _started_promotions()),
        "product": listing.product_options(db, f),
    }


@router.get("/items", response_model=ItemsResponse, response_model_exclude_unset=True)
def get_items(
    response: Response,
    user: Usuario = Depends(require_algun_permiso(PERMISOS_ITEMS)),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    ask: ItemsAsk = Depends(items_ask),
    period: SalesPeriod = Depends(sales_periodo),
    limit: int = Query(listing.DEFAULT_LIMIT, ge=1, le=listing.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    facets: bool = False,
    equipo_id: Optional[int] = Query(None, description="color layer (Productos' teams); omitted = the global one"),
    desglose_envio: bool = Query(
        False,
        description=(
            "with ml_metricas.ver: each row's metrics.envio, its 7d / 30d units shipped by ML Full and the rest (ERP), "
            "the ERP ones without shipping data counted apart (the Auditoría de stock's publication rows)"
        ),
    ),
    db: Session = Depends(get_view_db),
    # The application session, for the permission check. In production it IS `db` (FastAPI caches `get_db`
    # within a request); it is its own parameter so the permission never rides on the store-tables test seam,
    # and it works after the `rollback()` below because a new transaction begins on first use.
    auth_db: Session = Depends(get_db),
    status_provider: Callable[[], dict[str, Any]] = Depends(get_status_provider),
) -> dict[str, Any]:
    """One page of publications (one row per MLA) with the honest-state block, each with its effective row color (its
    own, otherwise its product's)."""
    timer = Timer("items")
    layer = colors.resolve_layer(auth_db, user, equipo_id)  # first: a team the user is not in is a 403
    can_see_margin, can_see_sales, sort = ask.can_see_margin, ask.can_see_sales, ask.sort
    ads_status = ask.ads_status
    try:
        markup = ask.markup(auth_db)
        with timer.stage("flags"):
            events_enabled = settings_store.get_setting("events.enabled").value is True
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)  # once: the list and the facets share the resolved pairs
        if not PermisosService(auth_db).tiene_algun_permiso(user, PERMISOS_PUBLICACIONES_ML):
            # In only by the Auditoría's permission: its PM scope, as the audit itself (metricas-auditoria S3).
            f = _in_pm_scope(f, user, auth_db)
        with timer.stage("list"):
            page = listing.list_items(
                db,
                f,
                sort,
                limit,
                offset,
                events=events_enabled,
                markup=markup,
                can_see_margin=can_see_margin,
                lines_db=auth_db,  # the PPP and sell in lines under the cost (only with the markup: same gate)
            )
        if can_see_sales:
            mlas = [item["item_id"] for item in page.items]
            # the period only when asked: an unasked read is the one this list always made
            own = {} if period.asked is None else {"periodo": period.asked}
            with timer.stage("metrics"):
                by_mla = row_metrics.metrics_by_mla(db, mlas, sell_in_out=can_see_margin, **own)
                # a period ending before today: the last sale and the ageing are read apart, as of today
                now = (
                    row_metrics.metrics_by_mla(db, mlas, sell_in_out=can_see_margin)
                    if period.asked is not None and period.asked[1] != board.today_business()
                    else None
                )
            _attach_metrics(page.items, by_mla, with_margin=can_see_margin, now=now)
            if desglose_envio:
                with timer.stage("envio"):
                    splits = row_metrics.fulfillment_by_mla(db, mlas, **own)
                _attach_envio(page.items, splits)
        with timer.stage("promo"):
            _attach_promo_aplicada(page.items)
        facet_counts = None
        if facets:
            with timer.stage("facets"):
                facet_counts = {**_facet_counts(db, f), "total": page.total}
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    with timer.stage("colors"):
        _attach_colors(
            auth_db,
            layer,
            page.items,
            lambda item: (item.get("link") or {}).get("producto_item_id"),
            lambda item: item.get("item_id"),  # a publication's own color wins (seleccion-por-publicacion S3)
        )
    with timer.stage("status"):
        data_state = status_provider()
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(rows=len(page.items), total=page.total)
    if ads_status is not None and page.ads_failed:
        ads_status = ads_status.degraded()
    body: dict[str, Any] = {
        "items": page.items,
        "total": page.total,
        "limit": limit,
        "offset": offset,
        "can_see_margin": can_see_margin,
        "events_enabled": events_enabled,
        "data_state": data_state,
    }
    if facet_counts is not None:
        body["facets"] = facet_counts
    if ads_status is not None:
        body["ads"] = _ads_out(ads_status)
    if page.markup_stats is not None:
        body["markup_stats"] = {
            "computed": page.markup_stats.computed,
            "null_by_reason": dict(page.markup_stats.null_by_reason),
            "ms": page.markup_stats.ms,
        }
    return body


@router.get("/facets", response_model=dict[str, Any])
def get_facets(
    response: Response,
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """The chip counts and the product option lists of the filter, alone (pubml-lentitud T2): the screen asks them
    next to `/items` without facets, so the rows paint without waiting for them. The very counts `/items?facets=true`
    answers (`_facet_counts`); the list's `total` is the rows' answer, never repeated here."""
    timer = Timer("facets")
    try:
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)
        with timer.stage("facets"):
            counts = _facet_counts(db, f)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit()
    return counts


@router.get("/mejores-ofertas/count", response_model=MejoresOfertasCountResponse)
def get_mejores_ofertas_count(
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """How many of the caller's active publications have better offers, for their top-bar badge. A PM is a user with
    (marca, categoria) assignments (`marcas_pm`), the same id the screen's `pms` filter takes; anyone else gets no PM
    and zero. The count is the listing's own total for the badge's link (`listing.count_items`), so the badge and the
    page it opens always agree."""
    try:
        if not mejores_ofertas.is_pm(db, user.id):
            return {"pm_id": None, "count": 0, "tienda_id": mejores_ofertas.MAIN_STORE_ID}
        listing.bound(db)
        return {
            "pm_id": user.id,
            "count": mejores_ofertas.count_for_pm(db, user.id),
            "tienda_id": mejores_ofertas.MAIN_STORE_ID,
        }
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # read-only, as every read of the screen


@router.get("/mejores-ofertas/por-pm", response_model=MejoresOfertasPorPmResponse)
def get_mejores_ofertas_por_pm(
    user: Usuario = Depends(require_permiso(PERMISO_MEJORES_OFERTAS_PMS)),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Each active PM's count of active publications with better offers, for the grouped top-bar notifier of those
    who review the PMs (`alertas.ver_mejores_ofertas_pms`). Every count is that PM's own badge count, all of them in
    one statement (`mejores_ofertas.counts_by_pm`), so each row equals the page it opens. PMs are the users the screen's `pms`
    filter lists (active, with `marcas_pm` assignments); most better offers first, then by name."""
    try:
        pairs = mejores_ofertas.pm_pairs(db)
        names = (
            dict(
                auth_db.query(Usuario.id, Usuario.nombre)
                .filter(Usuario.id.in_(list(pairs)), Usuario.activo.is_(True))
                .all()
            )
            if pairs
            else {}
        )
        listing.bound(db)
        counts = mejores_ofertas.counts_by_pm(db, {pm_id: pairs[pm_id] for pm_id in pairs if pm_id in names})
        rows = [{"pm_id": pm_id, "nombre": names[pm_id], "count": count} for pm_id, count in counts.items()]
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # read-only, as every read of the screen
    rows.sort(key=lambda row: (-row["count"], row["nombre"].casefold()))
    return {"pms": rows, "total": sum(row["count"] for row in rows), "tienda_id": mejores_ofertas.MAIN_STORE_ID}


def _summary_out(summary: listing.Summary) -> dict[str, Any]:
    """A parent row's Tipo, Estado and Precio (S6), as both the products and the groups answers carry them."""
    return {
        "kind_counts": summary.kind_counts,
        "status_counts": summary.status_counts,
        "price_min": summary.price_min,
        "price_max": summary.price_max,
    }


def _node_out(node: groups.Node) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": node.kind,
        "key": node.key,
        "label": node.label,
        "count": node.count,
        "leaf": node.leaf,
        "params": node.params,
    }
    for name in ("producto_item_id", "codigo", "family_id", "item_id"):
        if getattr(node, name) is not None:
            out[name] = getattr(node, name)
    out.update(_summary_out(node.summary))
    if node.negative_count is not None:  # the figures travel together, and only for a caller who may see margins
        out["negative_count"] = node.negative_count
        out["markup_min"] = None if node.markup_min is None else round(node.markup_min, 2)
        out["markup_max"] = None if node.markup_max is None else round(node.markup_max, 2)
        out["markup_siso_min"] = None if node.markup_siso_min is None else round(node.markup_siso_min, 2)
        out["markup_siso_max"] = None if node.markup_siso_max is None else round(node.markup_siso_max, 2)
        if node.markup_siso_applies is not None:
            out["markup_siso_applies"] = node.markup_siso_applies
    return out


@router.get("/groups", response_model=GroupsResponse, response_model_exclude_unset=True)
def get_groups(
    response: Response,
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    path: Optional[str] = Query(None, description="csv of the keys of the opened node, root first; empty = roots"),
    dimension: str = Query(groups.DEFAULT_DIMENSION, description=" | ".join(groups.DIMENSIONS)),
    familias: bool = Query(False, description="family nodes between a product and its publications"),
    limit: int = Query(groups.DEFAULT_LIMIT, ge=1, le=groups.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    restar_publicidad: Optional[bool] = Query(None, description="node markup after Ads cost (ver_ganancia)"),
    ads_desde: Optional[str] = Query(None, description="first day of the Ads period, YYYY-MM-DD (ver_ganancia)"),
    ads_hasta: Optional[str] = Query(None, description="last day of the Ads period, YYYY-MM-DD (ver_ganancia)"),
    equipo_id: Optional[int] = Query(None, description="color layer (Productos' teams); omitted = the global one"),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission check and the pricing tables (see `get_items`)
    ads_provider: AdsCostProvider = Depends(get_ads_provider),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """The children of one node of the Agrupado tree, a page of them, with their publication counts. The counts
    follow the same filters as `/items` (the store included), and each node's `params` select its publications there.
    With `ml_metricas.ver_ganancia`, also each node's `negative_count` and `markup_min`/`markup_max` (no average)."""
    timer = Timer("groups")
    layer = colors.resolve_layer(auth_db, user, equipo_id)  # a team the user is not in is a 403
    can_see_margin = PermisosService(auth_db).tiene_permiso(user, PERMISO_GANANCIA)
    if not can_see_margin and restar_publicidad:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para restar la publicidad",
        )
    keys = [key.strip() for key in (path or "").split(",") if key.strip()]
    try:
        levels = [*groups.levels_of(dimension), *([groups.KIND_FAMILY] if familias else [])]
        markup, ads_status = None, None
        if can_see_margin:
            ads_status = _ads_status(ads_provider, bool(restar_publicidad), *parse_ads_period(ads_desde, ads_hasta))
            markup = MarkupQuery(auth_db, MarkupFilter(), _ads_plan(ads_provider, ads_status), costos_tp)
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        with timer.stage("groups"):
            page = groups.list_groups(
                db, f, keys, familias=familias, limit=limit, offset=offset, markup=markup, dimension=dimension
            )
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    nodes = [_node_out(node) for node in page.nodes]
    # Only a product node is painted: its product's color (the other levels group several products).
    product_nodes = [node for node in nodes if node["kind"] == groups.KIND_PRODUCT]
    _attach_colors(auth_db, layer, product_nodes, lambda node: node.get("producto_item_id"))
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(level=page.level, rows=len(page.nodes), total=page.total)
    body: dict[str, Any] = {
        "dimension": dimension,
        "levels": levels,
        "level": page.level,
        "path": keys,
        "nodes": nodes,
        "total": page.total,
        "limit": limit,
        "offset": offset,
        "familias": familias,
    }
    if ads_status is not None:
        body["ads"] = _ads_out(ads_status.degraded() if page.ads_failed else ads_status)
    return body


def _product_out(
    row: board.Row,
    with_metrics: bool,
    with_margin: bool,
    has_figures: bool,
    offer_filter: bool,
    color_filter: bool,
    costs: Optional[dict[str, Any]] = None,
    lines: Optional[dict[str, Any]] = None,
    summary: listing.Summary = listing.EMPTY_SUMMARY,
) -> dict[str, Any]:
    no_product = row.product_item_id == NO_PRODUCT
    params = {groups.PARAM_NO_PRODUCT: "true"} if no_product else {groups.PARAM_PRODUCT: str(row.product_item_id)}
    if offer_filter:  # the rows ask mejor oferta of the product: opening one must ask it the same way
        params[OFFER_OF_PRODUCT] = "true"
    if color_filter:  # the rows ask the product's color, never a publication's own: opening one asks it the same way
        params[COLOR_OF_PRODUCT] = "true"
    out: dict[str, Any] = {
        "key": row.key,
        "product_item_id": None if no_product else row.product_item_id,
        "codigo": row.sku,
        "descripcion": row.title,
        "marca": row.marca,
        "publications_count": row.publications_count,
        "stock": row.stock,
        "params": params,
        **_summary_out(summary),
    }
    if with_margin and costs is not None:
        out["costo"] = costs.get(row.key)  # the product's cost, as a publication row carries it
    if with_margin and lines is not None:
        out.update(lines.get(row.key, listing.NO_COST_LINES))  # the PPP and sell in lines under that cost
    if with_metrics:
        out["metrics"] = _metrics_out(row, with_margin) if has_figures else None
    return out


@dataclass(frozen=True)
class ProductsAsk:
    """What a Producto-view request asks (`/products` and `/products/export` both read it): what the caller may see and the
    sort, already checked and parsed."""

    can_see_margin: bool
    can_see_sales: bool
    sort_name: str
    sort_dir: str
    then: tuple[tuple[str, bool], ...] = ()  # the sort keys after the first, each with whether it is descending


def products_ask(
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    orden: Optional[str] = Query(
        None,
        description=(
            "csv of: facturado_30d (default with ml_metricas.ver), unidades_7d, unidades_30d (ml_metricas.ver); "
            "markup_30d, markup_sell_30d (Markup real 30D c/ SO), total_gauss_30d (also ver_ganancia); titulo "
            "(the default without ml_metricas.ver)"
        ),
    ),
    direction: Optional[str] = Query(
        None, alias="dir", description="csv, one per orden key: asc or desc (default desc; asc by titulo)"
    ),
    auth_db: Session = Depends(get_db),  # the permission checks (see `get_items`)
) -> ProductsAsk:
    """The permission checks (403) and the parsing (422) of a Producto-view request's sort."""
    permisos = PermisosService(auth_db)
    can_see_margin = permisos.tiene_permiso(user, PERMISO_GANANCIA)
    can_see_sales = permisos.tiene_permiso(user, PERMISO_METRICAS)
    default = products.DEFAULT_SORT if can_see_sales else products.NEUTRAL_SORT
    try:
        pairs = listing.sort_pairs(orden, direction, default)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    known = [name for name, _ in pairs if name in products.PRODUCT_SORTS]
    if any(products.needs_metrics(name) for name in known) and not can_see_sales:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_METRICAS} para ordenar por las cifras de Métricas ML",
        )
    if any(products.needs_margin(name) for name in known) and not can_see_margin:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para ordenar por markup",
        )
    if len({name for name, _ in pairs}) < len(pairs):
        raise _unprocessable(FilterError("orden", "a sort key appears more than once"))
    directions = []
    for name, wanted in pairs:  # an unknown key is the 422 of `products.parse_sort`
        if wanted not in ("", "asc", "desc"):
            raise _unprocessable(FilterError("dir", "must be asc or desc"))
        directions.append(wanted or ("asc" if name == products.NEUTRAL_SORT else "desc"))
    then = tuple((name, wanted == "desc") for (name, _), wanted in zip(pairs[1:], directions[1:]))
    return ProductsAsk(can_see_margin, can_see_sales, pairs[0][0], directions[0], then)


class _StockAuditRead(NamedTuple):
    audit: Any  # stock_audit.Audit
    ordered: list[Any]  # its rows (or its groups, at the Marca / Categoría level) in the asked order
    started: Optional[frozenset[str]]
    rate: Any  # stock_audit.Rate
    can_see_sales: bool
    can_see_margin: bool
    nivel: str
    products: list[Any]  # the base rows in the asked order, whatever the level (the export lists them in their group)
    found: list[tuple[int, int]] = []  # with a search: (position, product) of the rows that match (`find_rows`)


@dataclass(frozen=True)
class StockAuditLevel:
    """The level of the Auditoría de stock (auditoria-stock-niveles S1) and the group it is drilled into."""

    nivel: str
    grupo_marca: Optional[str]
    grupo_categoria: Optional[str]


def stock_audit_level(
    nivel: str = Query(
        stock_audit.PRODUCTO,
        description=(
            "the rows: marca (one per brand, each with its categories), categoria (one per category) or producto "
            "(one per base product, the default)"
        ),
    ),
    grupo_marca: Optional[str] = Query(
        None, description="only the base products of this brand: a group row's grupo.marca (__none__ = no brand)"
    ),
    grupo_categoria: Optional[str] = Query(
        None,
        description="only the base products of this category: a group row's grupo.categoria (__none__ = none)",
    ),
) -> StockAuditLevel:
    """The level and drill of a stock audit request (422 an unknown level)."""
    if nivel not in stock_audit.NIVELES:
        raise _unprocessable(FilterError("nivel", f"unknown value {nivel}; known: {', '.join(stock_audit.NIVELES)}"))
    return StockAuditLevel(nivel, grupo_marca or None, grupo_categoria or None)


def stock_audit_canal(
    canal: str = Query(
        stock_audit.CANAL_ML,
        description=(
            "whose sales the sales columns show: ml (Mercado Libre, the default), fuera (every sale that is not ML, "
            "Tienda Nube included: Métricas ML's Por fuera) or todo (both added); the stock never changes"
        ),
    ),
) -> str:
    """The canal of a stock audit request (422 an unknown one)."""
    if canal not in stock_audit.CANALES:
        raise _unprocessable(FilterError("canal", f"unknown value {canal}; known: {', '.join(stock_audit.CANALES)}"))
    return canal


@dataclass(frozen=True)
class StockChoice:
    """The Stock filter of a request: the chosen and the hidden chips, and the old "Ocultar sin stock"."""

    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    hide_empty: bool = False

    def products(self, db: Session, f: PublicationFilter) -> Optional[frozenset[int]]:
        """The products it keeps under `f`; None when nothing is chosen."""
        kept = stock_audit.stocked_products(db, f) if self.hide_empty else None
        if self.include or self.exclude:
            chosen = stock_audit.products_by_stock(db, f, self.include, self.exclude)
            kept = chosen if kept is None else kept & chosen
        return kept


@dataclass(frozen=True)
class StockAuditAsk:
    """Métricas ML's own filters on the audit's table (auditoria-resto-metricas), resolved: `row_filter`, the board
    filter whose ROW filters (Solo con ventas, Ageing, Alertas) decide the products listed, with its PM scope (None:
    none is on); `stock`, the Stock filter; `fuera_view`, how the ventas por fuera are read."""

    row_filter: Optional[board.BoardFilter] = None
    scope_pairs: Optional[list[tuple[str, str]]] = None
    stock: StockChoice = StockChoice()
    fuera_view: row_metrics.FueraView = row_metrics.EVERY_FUERA_SALE
    # `row_filter` without the Marca, Categoría, Subcategoría, PM and Promo aplicada selections: what the facets of
    # those filters read, or choosing a value would leave its siblings out.
    open_row_filter: Callable[[], Optional[board.BoardFilter]] = lambda: None

    def for_facets(self) -> "StockAuditAsk":
        return replace(self, row_filter=self.open_row_filter())

    def products(self, db: Session, f: PublicationFilter) -> PublicationFilter:
        """`f` with only the products that pass; `f` itself when nothing asks. The Stock is each product's under `f`
        before the row filters, as the KPIs decide it."""
        kept = self.stock.products(db, f)
        if self.row_filter is not None:
            passing = stock_audit.passing_products(db, self.row_filter, self.scope_pairs)
            kept = passing if kept is None else kept & passing
        return f if kept is None else replace(f, products=tuple(sorted(kept)))


def stock_audit_ask(
    request: Request,
    user: Usuario = Depends(require_permiso(PERMISO_AUDITORIA_STOCK)),  # first: who may ask
    canal: str = Depends(stock_audit_canal),
    ocultar_sin_stock: bool = Query(
        False, description="hide the rows whose stock (ERP + Full) is 0: `product_stock=anywhere`, its old name"
    ),
    product_stock: Optional[str] = Query(
        None,
        description=f"csv of {', '.join(board.STOCK_CHOICES)}: Métricas ML's Stock filter on the row. The first three "
        "read its ERP stock; anywhere, ERP or Full, its variants and packs included, as the row's total",
    ),
    product_stock_exclude: Optional[str] = Query(None, description="the same values, to leave out"),
    solo_con_ventas: bool = Query(False, description="only the products with a unit sold in the period and `canal`"),
    ageing: Optional[str] = Query(None, description=f"csv of {', '.join(board.AGEING_BUCKETS)}"),
    ageing_exclude: Optional[str] = Query(None, description="the same values, to leave out"),
    alerts: Optional[str] = Query(
        None,
        description=f"csv of {', '.join((*board.ALERTS_FUERA, board.SIN_COSTO_ALERT))}, as Métricas ML's (sin_costo "
        "needs costos_tp; margen_cayendo, the profit view)",
    ),
    comparar_con: str = Query("periodo_anterior", description="what margen_cayendo compares with, as Métricas ML"),
    publicidad: Optional[str] = Query(None, description="off | mla | todo: the ads margen_cayendo subtracts"),
    costos_tp: bool = Query(False, description="the TP costs sin_costo and margen_cayendo read"),
    costo: str = Query(fuera.COSTOS[0], description=f"the ventas por fuera's cost: {' | '.join(fuera.COSTOS)}"),
    empresas: Optional[str] = Query(None, description="csv of empresas: only their ventas por fuera"),
    vendedores: Optional[str] = Query(None, description="csv of vendedores: only their ventas por fuera"),
    con_iva: bool = Query(True, description="canal=fuera: Facturado with VAT (false: without, as Métricas ML starts)"),
    # The screen's other filters, read here too (`filter_query`, `sales_periodo`, which document
    # them: the endpoints take this dependency first): the row filters are asked with them.
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    tiendas: Optional[str] = Query(None),
    marcas: Optional[str] = Query(None),
    categorias: Optional[str] = Query(None),
    subcategorias: Optional[str] = Query(None),
    pms: Optional[str] = Query(None),
    estado: Optional[str] = Query(None),
    estado_excluir: Optional[str] = Query(None),
    tipo: Optional[str] = Query(None),
    tipo_excluir: Optional[str] = Query(None),
    promo_aplicada: Optional[str] = Query(None),
    auth_db: Session = Depends(get_db),
) -> StockAuditAsk:
    """Métricas ML's filters on a stock audit request. The row filters are the board's: its permissions of the canal
    (403), its validation (422) and its reading, over the same filters the KPIs of the screen are asked with."""
    stock = StockChoice(
        ml_metricas._parse_choices(product_stock, "product_stock", board.STOCK_CHOICES),
        ml_metricas._parse_choices(product_stock_exclude, "product_stock_exclude", board.STOCK_CHOICES),
        ocultar_sin_stock,
    )
    ml_metricas._no_overlap(stock.include, stock.exclude, "product_stock")
    view = row_metrics.EVERY_FUERA_SALE
    if canal != stock_audit.CANAL_ML:
        if costo not in fuera.COSTOS:
            raise _unprocessable(FilterError("costo", f"unknown value {costo}; known: {', '.join(fuera.COSTOS)}"))
        view = row_metrics.FueraView(
            costo=costo,
            empresas=ml_metricas.parse_csv_strings(empresas, "empresas"),
            vendedores=ml_metricas.parse_csv_strings(vendedores, "vendedores"),
            con_iva=con_iva or canal != stock_audit.CANAL_FUERA,  # only that board has a Venta without VAT
        )
    if not (solo_con_ventas or ageing or ageing_exclude or alerts):
        return StockAuditAsk(stock=stock, fuera_view=view)
    ml_metricas.require_ver(request, user, auth_db)
    tp_solo = es_tplink_solo(auth_db, user)
    stores = ",".join(board.NO_STORE if s.strip() == "none" else s for s in tiendas.split(",")) if tiendas else None
    asked = ml_metricas.board_filter(
        request,
        date_from=date_from,
        date_to=date_to,
        comparar_con=comparar_con,
        group_by="product",
        dimension="marca",
        stores=stores,
        marcas=marcas,
        categorias=categorias,
        subcategorias=subcategorias,
        pms=pms,
        q=q,
        pub_status=estado,
        pub_type=tipo,
        pub_status_exclude=estado_excluir,
        pub_type_exclude=tipo_excluir,
        alerts=alerts,
        stock=None,
        stock_exclude=None,
        ageing=ageing,
        ageing_exclude=ageing_exclude,
        solo_con_ventas=solo_con_ventas,
        restar_publicidad=None,
        publicidad=publicidad,
        sort="gross",
        sort_dir="desc",
        canal=canal,
        costo=costo,
        empresas=empresas,
        vendedores=vendedores,
    )

    def resolved(f: board.BoardFilter, promo: Optional[str]) -> board.BoardFilter:
        return ml_metricas.board_filter_tp(
            f,
            costos_tp=costos_tp,
            promo_aplicada=promo,
            ocultar_sin_stock=False,  # the Stock is `stock`'s, over the same publications
            fuera_by_publication=True,
            stock_by_row=False,
            stock_anywhere_count=False,
            current_user=user,
            db=auth_db,
            tp_solo=tp_solo,
        )

    row_filter = resolved(asked, promo_aplicada)
    can_see_margin, scope_pairs = ml_metricas._viewer(auth_db, user, tp_solo, canal)
    ml_metricas._margin_gate(row_filter, can_see_margin)  # 403 for margen_cayendo or the ads without the profit view
    open_filter = replace(asked, marcas=(), categorias=(), subcategorias=(), pms=())
    return StockAuditAsk(row_filter, scope_pairs, stock, view, lambda: resolved(open_filter, None))


def _forbidden(detail: str) -> Exception:
    return api_error(status.HTTP_403_FORBIDDEN, ErrorCode.INSUFFICIENT_PERMISSIONS, detail)


def _fuera_view(
    user: Usuario, canal: str, permisos: PermisosService, auth_db: Session
) -> tuple[bool, bool, Optional[tuple[str, ...]]]:
    """canal=fuera|todo, as the Métricas board gates it (`acceso_canal`): 403 without every permission of
    `PERMISOS_CANAL[canal]` (fuera `ventas_fuera.ver_metricas_pdf`, todo that and `ml_metricas.ver`), for
    `tplink.solo` (por fuera has no TP lock) and without a linked GBP seller when the caller may see only their own
    (`visibilidad.alcance_vendedor`). Answers (sales, margin, seller scope): the sales are seen; the profit figures need
    the audit's own `ml_metricas.ver_ganancia` (the current markup columns are ML's) AND the board's profit view of
    the canal (`acceso_canal.can_see_margin`) with every fuera figure (`acceso_canal.faltan_fuera` empty: the audit has no per-figure
    blanking, so it shows none rather than one the caller may not see)."""
    for requisito in acceso_canal.PERMISOS_CANAL[canal]:
        if not acceso_canal.cumple(permisos, user, requisito):
            raise _forbidden(f"Se requiere el permiso {requisito[0][0]} para ver las ventas del canal {canal}")
    if es_tplink_solo(auth_db, user):
        raise _forbidden(f"{TPLINK_SOLO}: las ventas por fuera no están disponibles")
    try:
        alcance = vis.alcance_vendedor(auth_db, user, lambda codigo: permisos.tiene_permiso(user, codigo))
    except vis.SinVendedor as exc:
        raise _forbidden(str(exc)) from exc
    margin = (
        permisos.tiene_permiso(user, PERMISO_GANANCIA)
        and acceso_canal.can_see_margin(auth_db, user, canal)
        and not acceso_canal.faltan_fuera(permisos, user, canal)
    )
    return True, margin, alcance


def _in_pm_scope(f: PublicationFilter, user: Usuario, auth_db: Session) -> PublicationFilter:
    """The audit of a caller without full view, narrowed to their own (marca, categoria) pairs (metricas-auditoria S3,
    owner: "los pms que tengan auditoría ven como si tuvieran el filtro de pms activo, solo sus cosas"): the pairs of
    `pm_scope`, as the Métricas board scopes its rows, resolved from the authenticated user and never from the query.
    A `pms` filter can only narrow it (its pairs intersected with the scope); a full-view caller is unchanged. `f` has
    its `pms` resolved already (`listing.resolve_pm_pairs`)."""
    scope = pm_scope.get_pares_marca_categoria_usuario(auth_db, user)
    if scope is None:
        return f
    # Upper-cased by the database; trimmed here, as `filters.normalized_text` keys the products.
    own = {(marca.strip(), categoria.strip()) for marca, categoria in scope if marca and categoria}
    allowed = own & set(f.pm_pairs) if f.pms else own
    # An empty `pm_pairs` with `pms` set means NO pair (an empty audit), never "no filter" (`filters._pm` answers `false()`).
    return replace(f, pms=f.pms or (user.id,), pm_pairs=tuple(sorted(allowed)))


def _read_stock_audit(
    user: Usuario,
    f: PublicationFilter,
    orden: str,
    dir: str,
    db: Session,
    auth_db: Session,
    level: Optional[StockAuditLevel] = None,
    page: Optional[slice] = None,
    canal: str = stock_audit.CANAL_ML,
    ask: StockAuditAsk = StockAuditAsk(),
    periodo: Optional[tuple[date, date]] = None,
    find: Any = None,
) -> _StockAuditRead:
    """The stock audit for `user` (the view and its export share it): the order checked against what the caller may
    see (422 unknown, 403 a sales or margin order without its permission), every row built, narrowed to the drilled
    group and sorted; at the Marca / Categoría level the rows are grouped (`stock_audit.group_rows`) and the groups
    sorted by the same order. With `page` and an order that reads no detail column (`stock_audit.page_first`), the
    rows are sorted and cut first and only the page's rows get their detail (sales, Rotación, markups, Tipo/Estado);
    the total, the KPIs and the order are always over every row (pubml-lentitud L4). `canal` changes only the sales
    columns (`stock_audit.add_sales`); fuera and todo are gated as the Métricas board gates them (`_fuera_view`). `ask`: Métricas'
    own filters. `find` (a parsed search): where its rows are, in the read's `found`."""
    level = level or StockAuditLevel(stock_audit.PRODUCTO, None, None)
    permisos = PermisosService(auth_db)
    alcance: Optional[tuple[str, ...]] = None
    if canal == stock_audit.CANAL_ML:
        can_see_sales = permisos.tiene_permiso(user, PERMISO_METRICAS)
        can_see_margin = can_see_sales and permisos.tiene_permiso(user, PERMISO_GANANCIA)
    else:
        can_see_sales, can_see_margin, alcance = _fuera_view(user, canal, permisos, auth_db)
    if orden not in stock_audit.ORDERS:
        raise _unprocessable(FilterError("orden", f"unknown value {orden}; known: {', '.join(stock_audit.ORDERS)}"))
    if stock_audit.needs_sales(orden) and not can_see_sales:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_METRICAS} para ordenar por las cifras de Métricas ML",
        )
    if stock_audit.needs_margin(orden) and not can_see_margin:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para ordenar por markup o Total Gauss",
        )
    started = _started_promotions()
    page_first = page is not None and stock_audit.page_first(orden, level.nivel)
    products: list[Any] = []
    try:
        listing.bound(db)
        f = _in_pm_scope(listing.resolve_pm_pairs(db, f), user, auth_db)
        rate = stock_audit.read_rate(db)
        f = ask.products(db, f)
        audit = stock_audit.build(db, f, rate)
        stock_audit.add_groups(db, audit)
        if level.grupo_marca or level.grupo_categoria:
            audit = stock_audit.restrict(audit, level.grupo_marca, level.grupo_categoria)
        if page_first:
            products = stock_audit.sort_rows(audit.rows, orden, dir == "desc", started)
        stock_audit.enrich(
            db,
            auth_db,
            audit,
            products[page] if page_first else audit.rows,
            sales=can_see_sales,
            margin=can_see_margin,
            today=board.today_business(),
            canal=canal,
            alcance=alcance,
            periodo=periodo,
            fuera_view=ask.fuera_view,
        )
        if not page_first:  # the detail is in: the order may read it
            products = stock_audit.sort_rows(audit.rows, orden, dir == "desc", started)
        found = [] if find is None else stock_audit.find_rows(db, f, products, find)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    ordered = products
    if level.nivel != stock_audit.PRODUCTO:
        grouped = stock_audit.group_rows(audit.rows, level.nivel, level.grupo_marca)
        ordered = stock_audit.sort_rows(grouped, orden, dir == "desc", started)
    return _StockAuditRead(audit, ordered, started, rate, can_see_sales, can_see_margin, level.nivel, products, found)


def _stock_audit_out(read: _StockAuditRead, r: Any, orden: str, dir: str) -> dict[str, Any]:
    """One row of the read, a group or a base row, as the endpoint answers it."""
    if isinstance(r, stock_audit.Group):
        return stock_audit.group_out(
            r,
            read.audit.active,
            read.started,
            with_sales=read.can_see_sales,
            with_margin=read.can_see_margin,
            orden=orden,
            descending=dir == "desc",
        )
    return stock_audit.row_out(
        r, read.audit.active, read.started, with_sales=read.can_see_sales, with_margin=read.can_see_margin
    )


ROTACION_MAX_ITEMS = 500  # a Métricas ML page (50 by default) with room to spare
# The longest valid list: that many ids of the product id's 10 digits (below 2**31), each with its comma.
ROTACION_ID_DIGITS = len(str(2**31 - 1))  # longer is never an id (and `int()` refuses past 4300 digits: a 500)
ROTACION_MAX_LENGTH = ROTACION_MAX_ITEMS * (ROTACION_ID_DIGITS + 1)


class RotacionProducto(BaseModel):
    """A product's Rotación figures, the Auditoría de stock's own (`stock_audit.rotation_out`): the whole product,
    its stock now (ERP + Full) and its sales of the last 30 business days up to today."""

    item_id: int
    dias_cobertura: Optional[float] = None
    cobertura_infinita: bool
    rotacion: Optional[float] = None
    stock_promedio: Optional[float] = None
    stock_promedio_dias: Optional[int] = None  # 0: no photo yet, the stock now stands in (an approximation)
    stock_actual: Optional[int] = None
    vendidas_30d: int


class RotacionResponse(BaseModel):
    rows: list[RotacionProducto]


def _item_ids(item_ids: str) -> list[int]:
    """The asked product ids, each once and in order; a 422 for anything but 1 to `ROTACION_MAX_ITEMS` ASCII ids in
    the product id's range (as `CheckedProductId`: never a 500 from Python or Postgres)."""
    parts = item_ids.split(",")
    ids = [int(p) for p in parts if p.isascii() and p.isdigit() and len(p) <= ROTACION_ID_DIGITS]
    if not item_ids or len(parts) > ROTACION_MAX_ITEMS or len(ids) < len(parts) or not all(0 < i < 2**31 for i in ids):
        raise _unprocessable(
            FilterError("item_ids", f"a comma-separated list of 1 to {ROTACION_MAX_ITEMS} product ids")
        )
    return list(dict.fromkeys(ids))


@router.get("/rotacion", response_model=RotacionResponse)
def get_rotacion(
    item_ids: str = Query(..., max_length=ROTACION_MAX_LENGTH, description="Comma-separated product ids"),
    user: Usuario = Depends(require_permiso(PERMISO_METRICAS)),
    db: Session = Depends(get_view_db),
) -> RotacionResponse:
    """The Auditoría de stock's Rotación figures (Días de cobertura, Rotación (veces), Stock promedio) of these
    products, for another screen's rows (metricas-rotacion: Métricas ML). The same permission as the Auditoría's
    Rotación group (`ml_metricas.ver`); a product the Auditoría does not build is left out."""
    ids = _item_ids(item_ids)
    try:
        listing.bound(db)
        found = stock_audit.rotation_by_product(db, ids, board.today_business())
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    fields = RotacionProducto.model_fields
    return RotacionResponse(
        rows=[
            RotacionProducto(item_id=item, **{k: v for k, v in found[item].items() if k in fields})
            for item in ids
            if item in found
        ]
    )


@router.get("/stock-audit", response_model=StockAuditResponse, response_model_exclude_unset=True)
def get_stock_audit(
    user: Usuario = Depends(require_permiso(PERMISO_AUDITORIA_STOCK)),  # first: who may ask
    ask: StockAuditAsk = Depends(stock_audit_ask),
    f: PublicationFilter = Depends(filter_query),
    orden: str = Query("valor_total", description=f"one of {', '.join(stock_audit.ORDERS)}"),
    dir: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(listing.DEFAULT_LIMIT, ge=1, le=listing.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    level: StockAuditLevel = Depends(stock_audit_level),
    canal: str = Depends(stock_audit_canal),
    period: SalesPeriod = Depends(sales_periodo),
    find: Optional[str] = Query(
        None,
        max_length=200,
        description="buscar-en-tabla: answer where the rows matching this text sit in the whole table (`find`), with "
        "no rows; only with nivel=producto",
    ),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the Métricas permissions (see `get_items`)
) -> dict[str, Any]:
    """The Auditoría de stock view (`ml_publicaciones.ver_auditoria_stock`): one row per base product with stock,
    its variants under it, what its ERP and Full stock is worth at cost in USD and ARS (the day's BNA rate), and the
    KPI strip over every row (`stock_audit`). `nivel` groups the rows by brand or category (S1-S2), `grupo_*`
    narrows them to one group (rows, total and KPIs)."""
    search = None
    if find is not None:
        if level.nivel != stock_audit.PRODUCTO:
            raise _unprocessable(FilterError("find", "only the products can be searched (nivel=producto)"))
        search = ml_metricas._board_search(find)  # Métricas' find reads its text the same way
        if search is None:  # blank text is no search: it would match every row
            raise _unprocessable(FilterError("find", "write what to search"))
        offset, limit = 0, 0
    read = _read_stock_audit(
        user,
        f,
        orden,
        dir,
        db,
        auth_db,
        level,
        page=slice(offset, offset + limit),
        canal=canal,
        ask=ask,
        periodo=period.asked,
        find=search,
    )
    matches = [ml_metricas.FindMatch(index=i, key=str(product)) for i, product in read.found]
    found = {"find": {"total": len(matches), "matches": matches[: ml_metricas.FIND_MAX_MATCHES]}} if search else {}
    drilled = (
        {"grupo_nombres": stock_audit.drill_names(read.audit, level.grupo_marca, level.grupo_categoria)}
        if level.grupo_marca or level.grupo_categoria
        else {}
    )
    return {
        **drilled,
        **found,
        "rows": [_stock_audit_out(read, r, orden, dir) for r in read.ordered[offset : offset + limit]],
        "can_see_sales": read.can_see_sales,
        "can_see_margin": read.can_see_margin,
        "total": len(read.ordered),
        "limit": limit,
        "offset": offset,
        "orden": orden,
        "dir": dir,
        "tipo_cambio": read.rate.usd_ars,
        "tipo_cambio_fecha": read.rate.fecha,
        "periodo": {"date_from": period.applied[0], "date_to": period.applied[1]},
        "kpis": stock_audit.kpis(read.audit, read.started),
    }


@router.get("/stock-audit/facets", response_model=dict[str, Any])
def get_stock_audit_facets(
    user: Usuario = Depends(require_permiso(PERMISO_AUDITORIA_STOCK)),  # first: who may ask
    ask: StockAuditAsk = Depends(stock_audit_ask),
    f: PublicationFilter = Depends(filter_query),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the PM scope (`_in_pm_scope`)
) -> dict[str, Any]:
    """The Marca and Subcategoría lists of the Auditoría de stock's product filter (its own screen, owner 16/12:
    the filters it had inside Métricas): `listing.product_options` under the audit's filters, as Publicaciones ML
    offers them; categories and PMs are the catalog's. A caller without full view is offered only what their own
    pairs hold, as the audit shows only those (`_in_pm_scope`). `stock`: the table's rows each Stock chip has, under every
    other filter."""
    try:
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)
        scoped = _in_pm_scope(f, user, auth_db)
        # each count ignores its own selection: the Stock's, the Stock filter; the lists' and the promo's, theirs
        stock = stock_audit.stock_counts(db, replace(ask, stock=StockChoice()).products(db, scoped))
        every = PublicationFilter(q=f.q, stores=f.stores, no_store=f.no_store, status=f.status, listing=f.listing)
        every = replace(every, status_exclude=f.status_exclude, listing_exclude=f.listing_exclude)
        passing = ask.for_facets().products(db, every).products
        f, scoped = replace(f, products=passing), replace(scoped, products=passing) if scoped is not f else None
        product = listing.product_options(db, f, scope=scoped)
        scoped = scoped or f
        started = _started_promotions()
        # the promo counts over the audit's own set (its PM scope too), ignoring `promo_aplicada`; null, never 0,
        # when the promotions database cannot be read
        promo = None if started is None else listing.promo_facet(db, scoped, started)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    return {"product": product, "promo": promo, "stock": stock}


def _attach_group_products(read: _StockAuditRead, groups: list[dict[str, Any]], orden: str, dir: str) -> None:
    """The export's group rows (S5) with their base rows in the asked order: a category's under it, a brand's under
    each of its categories."""
    by_group: dict[tuple[Optional[str], Optional[str]], list[dict[str, Any]]] = defaultdict(list)
    for r in read.products:
        out = _stock_audit_out(read, r, orden, dir)
        by_group[(r.group.marca, r.group.categoria)].append(out)
        by_group[(None, r.group.categoria)].append(out)
    for group in groups:
        for categoria in group.get("categorias", []):
            categoria["filas"] = by_group[(categoria["grupo"]["marca"], categoria["grupo"]["categoria"])]
        if "categorias" not in group:
            group["filas"] = by_group[(group["grupo"]["marca"], group["grupo"]["categoria"])]


@router.get("/stock-audit/export")
def export_stock_audit(
    user: Usuario = Depends(require_permiso(PERMISO_AUDITORIA_STOCK)),  # first: who may ask
    ask: StockAuditAsk = Depends(stock_audit_ask),
    f: PublicationFilter = Depends(filter_query),
    orden: str = Query("valor_total", description=f"one of {', '.join(stock_audit.ORDERS)}"),
    dir: str = Query("desc", pattern="^(asc|desc)$"),
    level: StockAuditLevel = Depends(stock_audit_level),
    canal: str = Depends(stock_audit_canal),
    period: SalesPeriod = Depends(sales_periodo),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
) -> Response:
    """The Auditoría de stock as an Excel workbook (L7): EVERY row of the view (not the page) in its order, with the
    same filters and permissions, each base product followed by its variants and packs (`export.stock_audit_lines`).
    The audit is built in memory as the view builds it, so the file is one response, not a stream."""
    read = _read_stock_audit(
        user,
        f,
        orden,
        dir,
        db,
        auth_db,
        level,
        canal=canal,
        ask=ask,
        periodo=period.asked,
    )
    rows = [_stock_audit_out(read, r, orden, dir) for r in read.ordered]
    if read.nivel != stock_audit.PRODUCTO:
        _attach_group_products(read, rows, orden, dir)
    # the costo SI columns: the costs the stock was valued at (one read, `Audit.costos`); only a product the valuation
    # did not read is read here, in one query for the file
    ids = export.stock_audit_product_ids(rows)
    costo_si = {i: read.audit.costos[i] for i in ids if i in read.audit.costos}
    faltan = ids - costo_si.keys()
    if faltan:
        costo_si.update(lote.actuales(auth_db, faltan, tipo_cambio=read.rate.usd_ars))
    lines = export.stock_audit_lines(
        rows,
        sales=read.can_see_sales,
        margin=read.can_see_margin,
        costo_si=costo_si,
        periodo=period.asked,
        sin_iva=not ask.fuera_view.con_iva,
    )
    filename = f"publicaciones-ml-auditoria-stock-{date.today().isoformat()}.xlsx"
    return Response(
        export.workbook(lines, "Auditoría de stock"),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/products", response_model=ProductsResponse, response_model_exclude_unset=True)
def get_products(
    response: Response,
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    ask: ProductsAsk = Depends(products_ask),
    limit: int = Query(listing.DEFAULT_LIMIT, ge=1, le=listing.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    equipo_id: Optional[int] = Query(None, description="color layer (Productos' teams); omitted = the global one"),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the color layer and its colors (see `get_items`)
) -> dict[str, Any]:
    """The Producto view: one page of product rows over the MLAs the filters select, and the active products without
    publications (unless a filter asks about the publications), with Métricas ML's figures
    and each product's row color."""
    timer = Timer("products")
    layer = colors.resolve_layer(auth_db, user, equipo_id)  # a team the user is not in is a 403
    can_see_margin, can_see_sales, sort_name, sort_dir = (
        ask.can_see_margin,
        ask.can_see_sales,
        ask.sort_name,
        ask.sort_dir,
    )
    try:
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        with timer.stage("products"):
            page = products.list_products(
                db,
                f,
                sort_name,
                sort_dir == "desc",
                limit,
                offset,
                then=ask.then,
                cost=can_see_margin,
                pricing_db=auth_db,
                sell=can_see_margin,
            )
        if f.sin_mla:  # the rows are the Sin MLA products: their total is the count
            sin_mla_count = page.total
        else:
            with timer.stage("sin_mla"):
                sin_mla_count = _sin_mla_count_or_none(db, f)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(rows=len(page.rows), total=page.total)
    rows = [
        _product_out(
            row,
            can_see_sales,
            can_see_margin,
            row.key not in page.without_figures,
            f.oferta is not None,
            bool(f.colors or f.no_color),
            page.costs,
            page.lines,
            page.summaries.get(row.key, listing.EMPTY_SUMMARY),
        )
        for row in page.rows
    ]
    for row in rows:
        if row["key"] in page.all_deleted:
            row["all_deleted"] = True
    _attach_colors(auth_db, layer, rows, lambda row: row["product_item_id"])
    _attach_pxq(db, rows)
    _attach_oc_pendiente(db, rows)
    applied = products.applied_sort(f, sort_name, sort_dir == "desc", ask.then)
    applied_keys = ((applied[0], applied[1]), *applied[2])
    return {
        "rows": rows,
        "total": page.total,
        "mla_count": page.mla_count,
        "limit": limit,
        "offset": offset,
        "orden": ",".join(name for name, _ in applied_keys),
        "dir": ",".join("desc" if desc else "asc" for _, desc in applied_keys),
        "can_see_margin": can_see_margin,
        **({} if sin_mla_count is None else {"sin_mla_count": sin_mla_count}),
    }


class ProductIdsResponse(BaseModel):
    item_ids: list[int]
    count: int
    sin_producto: int  # matching publications with no linked product: no bulk action reaches them
    fuera_de_catalogo: int  # linked products gone from the ERP catalog: left out, no bulk write can price them


PRODUCT_IDS_OVER_CAP = "demasiados_productos"


def _check_markup_filter(
    user: Usuario,
    auth_db: Session,
    markup_neg: Optional[bool],
    markup_min: Optional[str],
    markup_max: Optional[str],
) -> bool:
    """Whether the request filters by markup; doing so needs `ml_metricas.ver_ganancia` (403 otherwise)."""
    asks_for_margin = bool(markup_neg or (markup_min or "").strip() or (markup_max or "").strip())
    if asks_for_margin and not PermisosService(auth_db).tiene_permiso(user, PERMISO_GANANCIA):
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para filtrar por markup",
        )
    return asks_for_margin


def _markup_query(
    auth_db: Session,
    markup_neg: Optional[bool],
    markup_min: Optional[str],
    markup_max: Optional[str],
    costos_tp: Optional[CostosTp] = None,
) -> MarkupQuery:
    markup_filter = parse_markup_filter(markup_neg=markup_neg, markup_min=markup_min, markup_max=markup_max)
    return MarkupQuery(auth_db, markup_filter, tp=costos_tp)


@router.get("/product-ids", response_model=ProductIdsResponse)
def get_product_ids(
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    markup_neg: Optional[bool] = Query(None, description="ANY variation negative (ver_ganancia), as in /items"),
    markup_min: Optional[str] = Query(None, description="worst variation >= this percent (ver_ganancia)"),
    markup_max: Optional[str] = Query(None, description="worst variation <= this percent (ver_ganancia)"),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission check and the pricing tables (see `get_items`)
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """The linked products of the publications the filters select -- the markup filters included, applied as
    `/items` applies them: the set a bulk pricing action acts on. Over `products.MAX_PRODUCT_IDS` it is a 422
    naming the count, never a truncated list."""
    asks_for_margin = _check_markup_filter(user, auth_db, markup_neg, markup_min, markup_max)
    try:
        markup = _markup_query(auth_db, markup_neg, markup_min, markup_max, costos_tp) if asks_for_margin else None
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        found = products.product_ids(db, f, markup)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except products.TooManyProducts as exc:
        error = api_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            PRODUCT_IDS_OVER_CAP,
            f"El filtro selecciona {exc.count} productos; una acción masiva admite hasta {exc.cap}. Acotá el filtro.",
        )
        error.detail["count"] = exc.count
        error.detail["max"] = exc.cap
        raise error from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    return {
        "item_ids": found.item_ids,
        "count": len(found.item_ids),
        "sin_producto": found.sin_producto,
        "fuera_de_catalogo": found.fuera_de_catalogo,
    }


class StatusItemIdsResponse(BaseModel):
    item_ids: list[str]
    count: int
    no_aplican: int  # the rest of the filtered set: another status, or deleted -- the bulk action leaves them alone


STATUS_ITEM_IDS_OVER_CAP = "demasiadas_publicaciones"


def _over_cap(exc: "status_targets.TooManyPublications", what: str, hint: str) -> Exception:
    """The 422 of a bulk pause / activate set over its cap, naming the count: never a truncated list."""
    error = api_error(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        STATUS_ITEM_IDS_OVER_CAP,
        f"{what} {exc.count} publicaciones; una acción masiva admite hasta {exc.cap}. {hint}",
    )
    error.detail["count"] = exc.count
    error.detail["max"] = exc.cap
    return error


@router.get("/status-item-ids", response_model=StatusItemIdsResponse)
def get_status_item_ids(
    target: Literal["paused", "active"] = Query(..., description="the status the bulk action asks for"),
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    _may_change: Usuario = Depends(require_permiso(PERMISO_PAUSAR)),
    f: PublicationFilter = Depends(filter_query),
    markup_neg: Optional[bool] = Query(None, description="ANY variation negative (ver_ganancia), as in /items"),
    markup_min: Optional[str] = Query(None, description="worst variation >= this percent (ver_ganancia)"),
    markup_max: Optional[str] = Query(None, description="worst variation <= this percent (ver_ganancia)"),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission checks and the pricing tables (see `get_items`)
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """The publications of the filtered set -- the markup filters included, applied as `/items` applies them -- that
    a bulk pause / activate acts on: only active ones are paused, only paused ones activated, never a deleted one.
    Needs `ml_publicaciones.pausar`. Over `caps.MAX_STATUS_ITEM_IDS` it is a 422 naming the count, never a
    truncated list."""
    asks_for_margin = _check_markup_filter(user, auth_db, markup_neg, markup_min, markup_max)
    try:
        markup = _markup_query(auth_db, markup_neg, markup_min, markup_max, costos_tp) if asks_for_margin else None
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        found = status_targets.status_item_ids(db, f, target, markup)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except status_targets.TooManyPublications as exc:
        raise _over_cap(exc, "El filtro selecciona", "Acotá el filtro.") from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    return {"item_ids": found.item_ids, "count": len(found.item_ids), "no_aplican": found.no_aplican}


CheckedItemId = Annotated[str, StringConstraints(pattern=admin.ITEM_ID_PATTERN)]


# A product id is a positive int4 in the store (`producto_item_id`): one outside that range is a 422 here, never a
# 500 from Postgres.
CheckedProductId = Annotated[int, Field(gt=0, le=2**31 - 1)]


class CheckedStatusItemIdsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no filter takes part: a stray filter field is refused, not ignored

    target: Literal["paused", "active"]
    # Only a ceiling against abusive payloads (a "Todos" page shows every matching row, `caps.MAX_CHECKED_IDS`): the
    # bulk cap counts the publications that can take the status, so going over it is `_over_cap`'s 422 naming the count.
    item_ids: list[CheckedItemId] = Field(default_factory=list, max_length=caps.MAX_CHECKED_IDS)
    producto_ids: list[CheckedProductId] = Field(default_factory=list, max_length=caps.MAX_CHECKED_IDS)

    @model_validator(mode="after")
    def _something_checked(self) -> "CheckedStatusItemIdsRequest":
        if not self.item_ids and not self.producto_ids:
            raise ValueError("check at least one publication or product")
        return self


@router.post("/status-item-ids/checked", response_model=StatusItemIdsResponse)
def post_checked_status_item_ids(
    body: CheckedStatusItemIdsRequest,
    _user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    _may_change: Usuario = Depends(require_permiso(PERMISO_PAUSAR)),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """The checked rows' publications that a bulk pause / activate acts on (seleccion-por-publicacion S2): exactly
    the checked publications -- never the other publications of their product -- plus every publication of a checked
    product row (Producto view). Only active ones are paused, only paused ones activated, never a deleted one; the
    rest, and a checked MLA we do not have, are counted in `no_aplican`. No filter takes part. Read-only, needs
    `ml_publicaciones.pausar`; over `caps.MAX_STATUS_ITEM_IDS` it is a 422 naming the count."""
    try:
        listing.bound(db)
        found = status_targets.checked_status_item_ids(db, body.item_ids, body.producto_ids, body.target)
    except status_targets.TooManyPublications as exc:
        raise _over_cap(exc, "Lo marcado suma", "Marcá menos filas.") from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # read-only work; nothing was written
    return {"item_ids": found.item_ids, "count": len(found.item_ids), "no_aplican": found.no_aplican}


class ExclusionItemIdsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    excluido: bool
    item_ids: list[CheckedItemId] = Field(default_factory=list, max_length=caps.MAX_CHECKED_IDS)
    producto_ids: list[CheckedProductId] = Field(default_factory=list, max_length=caps.MAX_CHECKED_IDS)

    @model_validator(mode="after")
    def _something_checked(self) -> "ExclusionItemIdsRequest":
        if not self.item_ids and not self.producto_ids:
            raise ValueError("check at least one publication or product")
        return self


@router.get("/hay-mejores-exclusion-item-ids", response_model=StatusItemIdsResponse)
def get_hay_mejores_exclusion_item_ids(
    excluido: bool = Query(..., description="true: pubs that can be excluded; false: that can be re-included"),
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    _may_write: Usuario = Depends(require_permiso("promos.escribir")),
    f: PublicationFilter = Depends(filter_query),
    markup_neg: Optional[bool] = Query(None, description="ANY variation negative (ver_ganancia), as in /items"),
    markup_min: Optional[str] = Query(None, description="worst variation >= this percent (ver_ganancia)"),
    markup_max: Optional[str] = Query(None, description="worst variation <= this percent (ver_ganancia)"),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """Filtered MLAs for bulk hay_mejores exclude/include. Needs `promos.escribir`. Cap as status bulk."""
    from app.services.ml_publications.view import exclusion_targets

    asks_for_margin = _check_markup_filter(user, auth_db, markup_neg, markup_min, markup_max)
    try:
        markup = _markup_query(auth_db, markup_neg, markup_min, markup_max, costos_tp) if asks_for_margin else None
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        found = exclusion_targets.exclusion_item_ids(db, f, excluido=excluido, markup=markup)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except status_targets.TooManyPublications as exc:
        raise _over_cap(exc, "El filtro selecciona", "Acotá el filtro.") from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()
    return {"item_ids": found.item_ids, "count": len(found.item_ids), "no_aplican": found.no_aplican}


@router.post("/hay-mejores-exclusion-item-ids/checked", response_model=StatusItemIdsResponse)
def post_checked_hay_mejores_exclusion_item_ids(
    body: ExclusionItemIdsRequest,
    _user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    _may_write: Usuario = Depends(require_permiso("promos.escribir")),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """Checked rows' MLAs for bulk hay_mejores exclude/include (same widening as status bulk)."""
    from app.services.ml_publications.view import exclusion_targets

    try:
        listing.bound(db)
        found = exclusion_targets.checked_exclusion_item_ids(
            db, body.item_ids, body.producto_ids, excluido=body.excluido
        )
    except status_targets.TooManyPublications as exc:
        raise _over_cap(exc, "Lo marcado suma", "Marcá menos filas.") from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()
    return {"item_ids": found.item_ids, "count": len(found.item_ids), "no_aplican": found.no_aplican}


class CriteriosItemIdsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[CheckedItemId] = Field(default_factory=list, max_length=caps.MAX_CHECKED_IDS)
    producto_ids: list[CheckedProductId] = Field(default_factory=list, max_length=caps.MAX_CHECKED_IDS)

    @model_validator(mode="after")
    def _something_checked(self) -> "CriteriosItemIdsRequest":
        if not self.item_ids and not self.producto_ids:
            raise ValueError("check at least one publication or product")
        return self


@router.get("/hay-mejores-criterios-item-ids", response_model=StatusItemIdsResponse)
def get_hay_mejores_criterios_item_ids(
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    _may_write: Usuario = Depends(require_permiso("promos.escribir")),
    f: PublicationFilter = Depends(filter_query),
    markup_neg: Optional[bool] = Query(None, description="ANY variation negative (ver_ganancia), as in /items"),
    markup_min: Optional[str] = Query(None, description="worst variation >= this percent (ver_ganancia)"),
    markup_max: Optional[str] = Query(None, description="worst variation <= this percent (ver_ganancia)"),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """Filtered MLAs for bulk hay_mejores criterios apply. Needs `promos.escribir`. Cap as status bulk."""
    from app.services.ml_publications.view import criterios_targets

    asks_for_margin = _check_markup_filter(user, auth_db, markup_neg, markup_min, markup_max)
    try:
        markup = _markup_query(auth_db, markup_neg, markup_min, markup_max, costos_tp) if asks_for_margin else None
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        found = criterios_targets.criterios_item_ids(db, f, markup=markup)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except status_targets.TooManyPublications as exc:
        raise _over_cap(exc, "El filtro selecciona", "Acotá el filtro.") from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()
    return {"item_ids": found.item_ids, "count": len(found.item_ids), "no_aplican": found.no_aplican}


@router.post("/hay-mejores-criterios-item-ids/checked", response_model=StatusItemIdsResponse)
def post_checked_hay_mejores_criterios_item_ids(
    body: CriteriosItemIdsRequest,
    _user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    _may_write: Usuario = Depends(require_permiso("promos.escribir")),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """Checked rows' MLAs for bulk hay_mejores criterios apply."""
    from app.services.ml_publications.view import criterios_targets

    try:
        listing.bound(db)
        found = criterios_targets.checked_criterios_item_ids(db, body.item_ids, body.producto_ids)
    except status_targets.TooManyPublications as exc:
        raise _over_cap(exc, "Lo marcado suma", "Marcá menos filas.") from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()
    return {"item_ids": found.item_ids, "count": len(found.item_ids), "no_aplican": found.no_aplican}


# ── CSV export of the current view ───────────────────────────────


def _csv_response(body: Any, name: str) -> StreamingResponse:
    filename = f"publicaciones-ml-{name}-{date.today().isoformat()}.csv"
    return StreamingResponse(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# buscar-en-tabla: the most matches one find answers (their positions; `total` still counts every match).
FIND_MAX_MATCHES = 500


class FindMatch(BaseModel):
    index: int
    key: str


class FindResponse(BaseModel):
    total: int
    matches: list[FindMatch]


def _find_filter(f: PublicationFilter, find: str) -> PublicationFilter:
    """The list's filter with `find` as its search (the list's own grammar, `promo:` resolved): the rows it keeps
    are the ones `find` matches."""
    try:
        search = normalize_q(find)
        if search is None:  # blank text is no search: it would match every row
            raise FilterError("find", "Escribí qué buscar")
        return _resolve_promo_search(replace(f, q=search))
    except FilterError as exc:
        raise _unprocessable(exc) from exc


def _positions(ordered: Sequence[Any], matching: set[Any]) -> FindResponse:
    """Where the `matching` keys sit in `ordered` (0-based), at most `FIND_MAX_MATCHES` of them."""
    found = [FindMatch(index=i, key=str(key)) for i, key in enumerate(ordered) if key in matching]
    return FindResponse(total=len(found), matches=found[:FIND_MAX_MATCHES])


@router.get("/items/find", response_model=FindResponse)
def find_items(
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    ask: ItemsAsk = Depends(items_ask),  # the list's own checks and sort
    find: str = Query(min_length=1, max_length=200),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
) -> FindResponse:
    """Where the publications matching `find` sit in the WHOLE current list (buscar-en-tabla S1/S2): their 0-based
    index in the list's order (`listing.ordered_keys`: same filters, search, sort and markup as `/items`), so the page
    jumps to them instead of filtering. At most `FIND_MAX_MATCHES` positions; `total` counts them all."""
    try:
        events = settings_store.get_setting("events.enabled").value is True
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)
        matching = set(db.execute(build_base_select(_find_filter(f, find), T.i.item_id)).scalars())
        if not matching:
            return FindResponse(total=0, matches=[])
        ordered = listing.ordered_keys(
            db,
            f,
            ask.sort,
            None,  # every row: the positions are over the whole list
            events=events,
            markup=ask.markup(auth_db),
            can_see_margin=ask.can_see_margin,
        )
        return _positions(ordered, matching)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written


@router.get("/products/find", response_model=FindResponse)
def find_products(
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    ask: ProductsAsk = Depends(products_ask),  # the Producto view's own checks and sort
    find: str = Query(min_length=1, max_length=200),
    db: Session = Depends(get_view_db),
) -> FindResponse:
    """`/items/find` for the Producto view: where the products matching `find` (by themselves or through one of their
    publications) sit in its whole list, in its order (`products.ordered_product_keys`)."""
    descending = ask.sort_dir == "desc"
    sell = ask.can_see_margin  # the same rows `/products` reads (Real 30D c/ SISO for margin readers)
    try:
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)
        matching = set(
            products.ordered_product_keys(db, _find_filter(f, find), ask.sort_name, descending, None, then=ask.then)
        )
        if not matching:
            return FindResponse(total=0, matches=[])
        ordered = products.ordered_product_keys(db, f, ask.sort_name, descending, None, then=ask.then, sell=sell)
        return _positions(ordered, matching)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()


@router.get("/items/export")
def export_items(
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    ask: ItemsAsk = Depends(items_ask),  # the list's own checks and parsing: the file cannot show what it cannot
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission checks and the pricing tables of the keys (see `get_items`)
) -> StreamingResponse:
    """Every publication of the current view as a CSV, in the list's order (the markup sort and filter included),
    STREAMED page by page with the list's own columns; the Métricas ML columns with `ml_metricas.ver`, the margin
    ones with `ml_metricas.ver_ganancia`.

    The request's short transaction fixes the ORDERED keys of EVERY row (no cap) and reads
    page 1, before the 200, so a bad state fails as a normal HTTP error. Each later page of `export.EXPORT_PAGE_SIZE`
    keys runs on its OWN short session (`get_background_db`) and reads its rows BY KEY: a change between pages can
    never repeat or drop a row (a row that stopped matching the filters is skipped). The request sessions are closed
    before the first byte: a session held for the whole download pins a pooled connection while the client reads
    (QueuePool incident, PR #811). A page failing mid-stream ends the file with an explicit error line."""
    columns = export.visible(
        export.ITEM_COLUMNS,
        sales=ask.can_see_sales,
        margin=ask.can_see_margin,
        costos_tp=ask.costos_tp is not None,
    )
    page_size = export.EXPORT_PAGE_SIZE
    try:
        events = settings_store.get_setting("events.enabled").value is True
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)  # once: every page gets the resolved pairs
        plan, ads_failed = ask.ads_plan, False
        if plan is not None:  # read ONCE, before the keys: the order, the selection and every row share it
            prefetched = export.PrefetchedAds(plan.provider, plan.date_from, plan.date_to)
            plan, ads_failed = replace(plan, provider=prefetched), prefetched.failed
        keys = listing.ordered_keys(
            db,
            f,
            ask.sort,
            None,  # every row: no bound
            events=events,
            markup=ask.markup(auth_db, plan),
            can_see_margin=ask.can_see_margin,
        )

        def read(session: Session, pricing: Session, page_keys: Sequence[str]) -> list[list[Any]]:
            nonlocal ads_failed
            page = listing.items_for_keys(session, f, list(page_keys), events=False, markup=ask.markup(pricing, plan))
            ads_failed = ads_failed or page.ads_failed
            by_mla = (
                row_metrics.metrics_by_mla(session, [i["item_id"] for i in page.items], sell_in_out=ask.can_see_margin)
                if ask.can_see_sales
                else {}
            )
            return export.lines(columns, [(item, by_mla.get(item["item_id"])) for item in page.items])

        first = read(db, auth_db, keys[:page_size])
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written

    def fetch(page_keys: Sequence[str]) -> list[list[Any]]:
        with get_background_db() as page_db:
            listing.bound(page_db)
            try:
                return read(page_db, page_db, page_keys)
            finally:
                page_db.rollback()

    # CLOSE the request sessions: nothing may stay tied to the response's lifetime.
    db.close()
    auth_db.close()

    def notes() -> list[str]:
        """The Ads asked and not applied -- unavailable, or failed while pricing -- as the list's `ads` block says."""
        status_ = ask.ads_status
        if status_ is None or not status_.requested or (status_.applied and not ads_failed):
            return []
        return [export.ADS_NOTE.format(reason=status_.degraded().reason if ads_failed else status_.reason)]

    stream = export.stream(columns, keys, first, fetch, page_size, "items", notes)
    return _csv_response(stream, "publicaciones")


@router.get("/products/export")
def export_products(
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    ask: ProductsAsk = Depends(products_ask),  # the Producto view's own checks and parsing
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
) -> StreamingResponse:
    """Every row of the Producto view as a CSV, in its order, streamed page by page exactly as `export_items` is
    (keys first, each later page by key on its own session, the request sessions closed before the first byte, an
    error line if a page fails); the figures with `ml_metricas.ver`, the margin with `ml_metricas.ver_ganancia`."""
    columns = export.visible(export.PRODUCT_COLUMNS, sales=ask.can_see_sales, margin=ask.can_see_margin)
    page_size = export.EXPORT_PAGE_SIZE
    descending = ask.sort_dir == "desc"
    try:
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        f = listing.resolve_pm_pairs(db, f)
        sell = ask.can_see_margin  # Real 30D c/ SISO: the Board's sell in / sell out, margin readers only
        keys = products.ordered_product_keys(db, f, ask.sort_name, descending, None, then=ask.then, sell=sell)

        def read(session: Session, page_keys: Sequence[int]) -> list[list[Any]]:
            page = products.products_for_keys(session, f, list(page_keys), sell=sell)
            return export.lines(columns, [(row, row.key not in page.without_figures) for row in page.rows])

        first = read(db, keys[:page_size])
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written

    def fetch(page_keys: Sequence[int]) -> list[list[Any]]:
        with get_background_db() as page_db:
            listing.bound(page_db)
            try:
                return read(page_db, page_keys)
            finally:
                page_db.rollback()

    db.close()
    auth_db.close()
    return _csv_response(export.stream(columns, keys, first, fetch, page_size, "productos"), "productos")


@router.get("/items/{item_id}/variations", response_model=VariationsResponse, response_model_exclude_unset=True)
def get_item_variations(
    response: Response,
    item_id: str = Path(..., pattern=admin.ITEM_ID_PATTERN),
    restar_publicidad: Optional[bool] = Query(None, description="markup after Ads cost (ver_ganancia)"),
    ads_desde: Optional[str] = Query(None, description="first day of the Ads period, YYYY-MM-DD (ver_ganancia)"),
    ads_hasta: Optional[str] = Query(None, description="last day of the Ads period, YYYY-MM-DD (ver_ganancia)"),
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),
    ads_provider: AdsCostProvider = Depends(get_ads_provider),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """The sub-rows of an expanded publication: per live variation its SKU, quantities, attributes and the product
    it is priced with; with `ml_metricas.ver_ganancia`, also that product's cost and the variation's markup (the
    Ads cost of the publication, per unit, applied the same way to every variation)."""
    timer = Timer("variations")
    can_see_margin = PermisosService(auth_db).tiene_permiso(user, PERMISO_GANANCIA)
    if not can_see_margin and restar_publicidad:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para restar la publicidad",
        )
    try:
        markup, ads_status = None, None
        if can_see_margin:
            ads_status = _ads_status(ads_provider, bool(restar_publicidad), *parse_ads_period(ads_desde, ads_hasta))
            markup = MarkupQuery(auth_db, MarkupFilter(), _ads_plan(ads_provider, ads_status), costos_tp)
        listing.bound(db)
        with timer.stage("variations"):
            found = variations.list_variations(db, item_id, markup)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    if found is None:
        raise api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, f"La publicación {item_id} no existe")
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(rows=len(found.variations))
    body: dict[str, Any] = {"item_id": item_id, "can_see_margin": can_see_margin, "variations": found.variations}
    if ads_status is not None:
        if found.ads_failed:
            ads_status = ads_status.degraded()
        body["ads"] = _ads_out(ads_status)
        if found.ads is not None:
            body["ads"]["publication"] = found.ads
    return body


@router.get("/items/{item_id}", response_model=ItemDetailResponse, response_model_exclude_unset=True)
def get_item_detail(
    response: Response,
    item_id: str = Path(..., pattern=admin.ITEM_ID_PATTERN),
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission checks and the pricing tables (see `get_items`)
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> dict[str, Any]:
    """The Resumen of one publication: its row, every stored field, stock per location, Full replenishment, all
    links and the product, how fresh each resource is and whether the caller may resynchronize it. With
    `ml_metricas.ver_ganancia`, also the product's cost, the row's markup and the breakdown of the markup. With
    `ml_metricas.ver`, the row carries the table row's Métricas figures (`metrics`, `sales_30d`), margin included only
    with `ver_ganancia` as in the list."""
    timer = Timer("detail")
    permisos = PermisosService(auth_db)
    can_see_margin = permisos.tiene_permiso(user, PERMISO_GANANCIA)
    can_see_sales = permisos.tiene_permiso(user, PERMISO_METRICAS)
    can_resync = permisos.tiene_permiso(user, PERMISO_GESTIONAR)
    can_change_status = permisos.tiene_permiso(user, PERMISO_PAUSAR)
    try:
        with timer.stage("flags"):
            events_enabled = settings_store.get_setting("events.enabled").value is True
        markup = MarkupQuery(auth_db, tp=costos_tp) if can_see_margin else None
        with timer.stage("detail"):
            found = detail.get_detail(db, item_id, events=events_enabled, markup=markup)
        if found is not None and can_see_sales:
            with timer.stage("metrics"):
                _attach_metrics(
                    [found["row"]],
                    row_metrics.metrics_by_mla(db, [item_id], sell_in_out=can_see_margin),  # as the list row
                    with_margin=can_see_margin,
                )
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    if found is None:
        raise api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, f"La publicación {item_id} no existe")
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(links=len(found["links"]))
    found["can_resync"] = can_resync
    found["can_change_status"] = can_change_status
    return found


def _page_cursor(cursor: Optional[str]) -> Optional[tuple[datetime, int]]:
    return events_view.decode_cursor(cursor) if cursor else None


@router.get("/items/{item_id}/events", response_model=EventsResponse, response_model_exclude_unset=True)
def get_item_events(
    response: Response,
    item_id: str = Path(..., pattern=admin.ITEM_ID_PATTERN),
    cursor: Optional[str] = Query(None, description="opaque position returned as next_cursor by the previous page"),
    limit: int = Query(events_view.DEFAULT_LIMIT, ge=1, le=events_view.MAX_LIMIT),
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """The Eventos tab: a page of the publication's events, newest first. With `events.enabled` off, an empty list
    (`enabled` false): the store writes no events then and none is invented."""
    timer = Timer("events")
    try:
        position = _page_cursor(cursor)
        with timer.stage("flags"):
            events_enabled = settings_store.get_setting("events.enabled").value is True
        with timer.stage("events"):
            found = events_view.list_events(db, item_id, enabled=events_enabled, cursor=position, limit=limit)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    if found is None:
        raise api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, f"La publicación {item_id} no existe")
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(rows=len(found.events))
    return {"enabled": events_enabled, "events": found.events, "next_cursor": found.next_cursor}


@router.get("/items/{item_id}/history", response_model=HistoryResponse, response_model_exclude_unset=True)
def get_item_history(
    response: Response,
    item_id: str = Path(..., pattern=admin.ITEM_ID_PATTERN),
    cursor: Optional[str] = Query(None, description="opaque position returned as next_cursor by the previous page"),
    limit: int = Query(history.DEFAULT_LIMIT, ge=1, le=history.MAX_LIMIT),
    tecnicos: bool = Query(False, description="include the technical lines in each entry's rows"),
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """The Historial tab: a page of the publication's change log, newest first, each row split into the business
    fields and the technical ones. Independent of the events flag (it reads the log, not the events)."""
    timer = Timer("history")
    try:
        position = _page_cursor(cursor)
        with timer.stage("history"):
            found = history.list_history(db, item_id, cursor=position, limit=limit, include_technical=tecnicos)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    if found is None:
        raise api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, f"La publicación {item_id} no existe")
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(rows=len(found.entries))
    return {
        "entries": found.entries,
        "next_cursor": found.next_cursor,
        "hidden_technical_count": found.hidden_technical_count,
    }


KPI_PERIOD_PRESETS = (7, 15, 30, 60, 90)  # days, ending today
KPI_DEFAULT_DAYS = 30


def _day(value: Optional[str], field: str) -> Optional[date]:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise FilterError(field, f"invalid date (YYYY-MM-DD): {value!r}") from exc


def kpi_period(periodo: Optional[str], desde: Optional[str], hasta: Optional[str]) -> tuple[date, date]:
    """The strip's own period: a preset of days ending today, or `desde`/`hasta` (each defaulting like Métricas:
    `hasta` to today, `desde` to the default length before it). The bounds are Métricas' own."""
    days = KPI_DEFAULT_DAYS
    if periodo is not None and periodo.strip():
        if (desde or "").strip() or (hasta or "").strip():
            raise FilterError("periodo", "cannot be combined with desde / hasta")
        if not periodo.strip().isdigit() or int(periodo) not in KPI_PERIOD_PRESETS:
            raise FilterError("periodo", f"must be one of {', '.join(map(str, KPI_PERIOD_PRESETS))}")
        days = int(periodo)
    last = _day(hasta, "hasta") or board.today_business()
    given = _day(desde, "desde")
    first = given or last - timedelta(days=days - 1)
    low, high = kpi_strip.MIN_BOARD_DATE, kpi_strip.MAX_BOARD_DATE
    bounds = f"must be between {low.isoformat()} and {high.isoformat()}"
    if given and not low <= given <= high:
        raise FilterError("desde", bounds)
    if not low <= last <= high:
        raise FilterError("hasta", bounds)
    if not low <= first <= high:  # a `desde` the client never sent comes from `hasta`: that is the one at fault
        raise FilterError("hasta", f"leaves the {days}-day period before {low.isoformat()}")
    if first > last:
        raise FilterError("desde", "is after hasta")
    if (last - first).days + 1 > kpi_strip.MAX_PERIOD_DAYS:
        raise FilterError("desde", f"the period cannot exceed {kpi_strip.MAX_PERIOD_DAYS} days")
    return first, last


def require_kpis_access(
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    auth_db: Session = Depends(get_db),
) -> Usuario:
    """The strip is Métricas' numbers, so it needs `ml_metricas.ver` on top of the screen's (owner decision 4).
    A dependency declared first: who may ask is decided before anything asked is validated."""
    if not PermisosService(auth_db).tiene_permiso(user, PERMISO_METRICAS):
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_METRICAS} para ver los KPIs",
        )
    return user


@router.get("/stats", response_model=StatsResponse)
def get_stats(
    response: Response,
    user: Usuario = Depends(
        require_algun_permiso(PERMISOS_PUBLICACIONES_ML)
    ),  # first: who may ask comes before what is asked
    f: PublicationFilter = Depends(filter_query),
    tarjetas_sin_mla: bool = Query(
        False,
        description="true: the Producto view's cards, which count its products without publications too, and the Sin"
        " MLA card (absent while a publication filter is on)",
    ),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission checks (see `get_items`)
) -> dict[str, Any]:
    """Productos' stat cards (`/stats-dinamicos`) over the MLAs the filters select: each card counts the products
    its click lists. The markup cards are margin figures: only with `ml_metricas.ver_ganancia`. The Sin MLA
    card (`tarjetas_sin_mla`) counts the products no publication is linked to, under the product filters; with it on,
    the other cards count the products without publications too, as the Producto view lists them."""
    timer = Timer("stats")
    can_see_margin = PermisosService(auth_db).tiene_permiso(user, PERMISO_GANANCIA)
    try:
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        with timer.stage("stats"):
            cards = stats.compute(db, f, markups=can_see_margin, producto_view=tarjetas_sin_mla)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(total=cards["total"])
    return {"stats": cards, "can_see_margin": can_see_margin}


@router.get("/kpis", response_model=KpisResponse, response_model_exclude_unset=True)
def get_kpis(
    response: Response,
    user: Usuario = Depends(require_kpis_access),
    f: PublicationFilter = Depends(filter_query),
    periodo: Optional[str] = Query(None, description="7, 15, 30 (default), 60 or 90 days ending today"),
    desde: Optional[str] = Query(None, description="first day of the period, YYYY-MM-DD (instead of periodo)"),
    hasta: Optional[str] = Query(None, description="last day of the period, YYYY-MM-DD (default: today)"),
    comparar_con: str = Query("periodo_anterior", description=" | ".join(board.COMPARE)),
    db: Session = Depends(get_view_db),
    auth_db: Session = Depends(get_db),  # the permission checks (see `get_items`)
) -> dict[str, Any]:
    """Métricas ML's KPI strip over the MLAs the filters select, for its own period. The figures are the Board's own
    (same serializer as `/ml-metricas/board`); the profit ones need `ml_metricas.ver_ganancia`."""
    timer = Timer("kpis")
    can_see_margin = PermisosService(auth_db).tiene_permiso(user, PERMISO_GANANCIA)
    try:
        if comparar_con not in board.COMPARE:
            raise FilterError("comparar_con", f"must be one of {', '.join(board.COMPARE)}")
        first, last = kpi_period(periodo, desde, hasta)
        if f.needs_events and settings_store.get_setting("events.enabled").value is not True:
            raise FilterError("evento", "requires the events flag (events.enabled) to be on")
        listing.bound(db)
        with timer.stage("kpis"):
            strip = kpis.compute(db, f, first, last, comparar_con)
    except FilterError as exc:
        raise _unprocessable(exc) from exc
    except DBAPIError as exc:
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    finally:
        db.rollback()  # ends the read-only work (and its SET LOCAL); nothing was written
    response.headers["Server-Timing"] = timer.server_timing()
    timer.emit(mla_count=strip.mla_count)
    figures = kpi_strip.build_kpis(strip.kpis, can_see_margin)
    return {
        "period": {"date_from": first, "date_to": last, "prev_from": strip.prev_from, "prev_to": strip.prev_to},
        "kpis": figures.model_dump(exclude=None if can_see_margin else {"total_gauss", "markup"}),
        "mla_count": strip.mla_count,
        "can_see_margin": can_see_margin,
    }


# ── Shipping cost of a product (S7b) ─────────────────────────────
# Read by the product panel's "Costo de envío del producto" block (Precios tab).


@router.get("/products/{item_id}/envio", response_model=OpcionesEnvioResponse)
def get_product_envio(
    item_id: int = Path(..., ge=1),
    date_from: Optional[date] = Query(None, description="First day of the sales period (default: 30 days to date_to)"),
    date_to: Optional[date] = Query(None, description="Last day of the sales period (default: today)"),
    user: Usuario = Depends(require_algun_permiso(PERMISOS_PUBLICACIONES_ML)),
    db: Session = Depends(get_view_db),
) -> dict[str, Any]:
    """The shipping costs a PM chooses the product's from: each active publication's own cost and units sold in the
    period (the most sold flagged), their `promedio`, `ponderado` (sales-weighted, null without sales) and `max`, and
    the stored choice with the cost it resolves to now (a `ponderado` choice always with the last 30 days, as every
    pricing caller resolves it) and a `warning` when a chosen publication is inactive or has no cost (it uses the
    MAX). No choice is `max`, today's behavior."""
    last = date_to or envio_real_service.hoy()
    first = date_from or last - timedelta(days=envio_real_service.DIAS_PONDERADO - 1)
    if first > last:
        raise _unprocessable(FilterError("date_from", "is after date_to"))
    try:
        listing.bound(db)  # the list's own `statement_timeout`, as every read of this router
        found = envio_producto.opciones_envio(db, item_id, first, last)
    except DBAPIError as exc:  # over `statement_timeout`: the controlled 503, never a bare 500
        if (slow := _database_error(exc)) is not None:
            raise slow from exc
        raise
    except envio_producto.CostosNoDisponibles as exc:
        logger.warning("Opciones de envío del producto %s: mlwebhook no disponible: %s", item_id, exc)
        raise api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            ENVIO_NO_DISPONIBLE,
            "No se pudieron leer los costos de envío de Mercado Libre; reintentá.",
        ) from exc
    finally:
        db.rollback()  # a read: ends its transaction
    if found is None:
        raise api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, f"El producto {item_id} no existe")
    return found
