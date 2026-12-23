"""Router: the Ads cost reads (`/ml-ads/...`, ml-billing-balance design D9, AR-1, AR-3, AR-4, AR-5).

Thin on purpose: it parses the query, checks `ml_metricas.ver_ganancia`, calls `services/ml_ads/read.py` and
serializes. Everything is computed at read time from the stored facts; nothing here calls Mercado Libre, and the only
writes are the brand contributions the team loads and the manual pick of a coupon line's campaign.

- `GET /ml-ads/by-mla`: Product Ads per MLA with any activity (cost 0 included) in `[date_from, date_to]`, with its single owner product
  (0 = "sin producto"), cost on the API basis and net of IVA, and the informational metrics. `mlas` narrows (CSV).
- `GET /ml-ads/by-product`: the read-time sum of those rows per owner, "sin producto" included. `product_ids` narrows.
- `GET /ml-ads/account-level`: Display per campaign (subtractable: its IVA basis is measured) and Brand Ads
  (informational only, no net cost). Never attributed to an MLA.
- `GET /ml-ads/display`: the Display tab (ml-ads-cupones-display S7): every Display campaign with its catalog, its
  summed figures, computed ratios (CTR, CPC, CPM, ROAS; null without a base), ML-attributed sales and its stored
  days (cost and attributed sales per day); the period totals; and the cost of each day (a day Display closed
  without activity reads zero; one never fetched is absent). Each campaign and the totals also carry `contribution`
  (what the Display brand contributions cover of the range: the campaign's own plus its share of whole-account ones)
  and `net` (`cost - contribution`).
- `GET /ml-ads/cupones`: the Cupones tab — coupon discount lines (`type=coupon`) whose Buenos Aires
  accreditation day falls in `[desde, hasta]`, grouped by `agrupar` (`cupon` = `meli_campaign`|
  `tienda` = the store of the sale's campaign, else of its order|`mla`|`campania`), summing the seller-funded part
  (the payment's `coupon_fee`, as the campaigns table counts it), `amount_total`, distinct sales and units once per
  `(order_id, item_index)` (by store: the order's units). Report only; does not change Métricas.
- `GET /ml-ads/cupones/campanias`: each stored seller coupon campaign live in `[desde, hasta]` (ml-coupon-campaigns
  S1): ML's used coupons and consumed budget next to the seller-funded lines attributed to it, the difference, and the
  range's lines a tie-break decided (several campaigns match: ML's used-coupon count, else the oldest campaign; owner
  21/12, cupones-igualar-ml) or with no campaign, for a manual pick. Sales count as in `GET /ml-ads/cupones` (relevant
  payment statuses, dated by approval); fully refunded ones come apart (`refunded_*`, `devueltas_orders`).
  `POST /ml-ads/cupones/asignaciones` records a manual pick (S8) and also needs `ml_metricas.gestionar_aportes_ads`;
  it writes only `ml_coupon_assignments`.
- `GET /ml-ads/cupones/pagados-ml`: the sales behind the campaigns table's "Cupón pagado por ML" row (owner 22/12), per
  store and paginated, with the ones whose store is not known apart.
- The three coupon reads above live on `cupones_router`, gated by their own `ml_ads.ver_cupones` alone (owner 21/12:
  "tp-link no carga nada"): the TP-Link role reads its store's coupons without the rest of ML Ads nor
  `ml_metricas.ver_ganancia`, and a TP-Link-only user never gets the brands' `aportes` nor the `net_amount` they leave.
  Everything else here, the pick included, keeps `ml_ads.ver` + `ml_metricas.ver_ganancia`.
- `GET /ml-ads/campaigns`: every catalogued Product Ads campaign with its Product Ads brand contributions, its cost in
  the range (ml-ads-brand-contribution S8) and what those contributions cover of it (ml-ads-contribution-redesign S6).
  `GET /ml-ads/contributions/preview` answers what a contribution would cover, taking the create body as its query.
  `POST /ml-ads/contributions`, `PUT|DELETE /ml-ads/contributions/{id}` load, edit and delete a contribution and also
  need `ml_metricas.gestionar_aportes_ads` (S7); they write only that table. A contribution's `channel` is
  `product_ads` (the default, a campaign of the Product Ads catalog) or `display` (ml-ads-display-contributions S2: a
  campaign of the Display catalog, or the advertiser's whole Display account when `campaign_id` is left out) or
  `coupon` (ml-coupon-campaigns S3: a stored seller coupon campaign, its seller as `advertiser_id`, over the
  seller-funded coupon cost attributed to it). An edit keeps its channel and campaign.

Every cost read above carries the `coverage` of the same range (ledger days not fetched, and mismatch days), so a gap is
never shown as zero spend. A range is `date_from <= date_to` and at most 366 days; `mlas` and `product_ids` take up
to 500 values; anything else is a 422 with the app's envelope and the offending `field`. A contribution body that
breaks its own shape (kind, value bounds, two decimals, date order, channel, a Product Ads or coupon one without
`campaign_id`) is FastAPI's standard 422 (`detail[].loc`); an unknown campaign, a coupon seller mismatch, an
overlapping range or an edit that changes the channel or the campaign is the app's envelope with `field`. Money is a
float with two decimals, rounded once here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.ml_ads import MlAdsCampaignContribution
from app.models.usuario import Usuario
from app.services import tplink_solo
from app.services.ml_ads import contributions, cupones, read
from app.services.ml_ads.iva import amount_without_iva
from app.services.ml_coupon_campaigns import ml_paid
from app.services.ml_coupon_campaigns import report as coupon_report
from app.services.permisos_modulos import PERMISO_ML_ADS, PERMISO_ML_ADS_CUPONES
from app.services.permisos_service import PermisosService
from app.services.tiendas_oficiales import TPLINK_CLAVE, StoreClaveNotConfigured, require_store_ids_for_clave

PERMISO_GANANCIA = "ml_metricas.ver_ganancia"
PERMISO_APORTES = "ml_metricas.gestionar_aportes_ads"
MAX_DAYS = 366
MAX_IDS = 500

router = APIRouter(
    prefix="/ml-ads",
    tags=["ML Ads"],
    # first: who may ask comes before what is asked. The screen has its own permission (owner 21/12: "no entiendo
    # porque no tiene un permiso propio"); the figures still need ver_ganancia.
    dependencies=[Depends(require_permiso(PERMISO_ML_ADS)), Depends(require_permiso(PERMISO_GANANCIA))],
)
# ML Ads > Cupones' reads: their own permission alone (owner 21/12: "tp-link no carga nada"). Registered next to
# `router` (app.main); the pick (POST /cupones/asignaciones) stays on `router`.
cupones_router = APIRouter(
    prefix="/ml-ads", tags=["ML Ads"], dependencies=[Depends(require_permiso(PERMISO_ML_ADS_CUPONES))]
)


# ── Schemas ──────────────────────────────────────────────────────


class CoverageDayOut(BaseModel):
    source: str
    advertiser_id: int
    day: date
    status: Optional[str] = None  # None: the day was never ledgered (not fetched, which is not zero spend)


class CoverageOut(BaseModel):
    data_through: Optional[date] = None
    missing_days: list[CoverageDayOut]
    mismatch_days: list[CoverageDayOut]


class AdsMetricsOut(BaseModel):
    """Money: `cost_api` is what the API returned, `cost_net` is net of IVA (the basis anything subtracted uses).
    Units and amounts are ML's attributed figures, informational only."""

    cost_api: float
    cost_net: float
    clicks: int
    prints: int
    direct_units: int
    indirect_units: int
    direct_amount: float
    indirect_amount: float
    organic_units: int
    organic_amount: float


class AdsMlaOut(AdsMetricsOut):
    mla: str
    owner_product_id: int


class AdsProductOut(AdsMetricsOut):
    product_id: int  # 0 = "sin producto"
    mlas_count: int


class ByMlaOut(BaseModel):
    coverage: CoverageOut
    items: list[AdsMlaOut]


class ByProductOut(BaseModel):
    coverage: CoverageOut
    products: list[AdsProductOut]


class DisplayCampaignOut(BaseModel):
    campaign_id: int
    cost_api: float
    cost_net: float
    prints: int
    clicks: int


class DisplayOut(BaseModel):
    subtractable: bool = True  # its IVA basis was measured and accepted (owner, Q10)
    cost_api: float
    cost_net: float
    prints: int
    clicks: int
    by_campaign: list[DisplayCampaignOut]


class BrandOut(BaseModel):
    subtractable: bool = False  # informational only (ADS-10): there is deliberately no net cost
    cost_informational: float
    prints: int
    clicks: int


class DisplayFiguresOut(BaseModel):
    cost: float
    prints: int
    clicks: int
    reach: int
    attributed_amount: float
    attributed_units: int
    ctr: Optional[float]
    cpc: Optional[float]
    cpm: Optional[float]
    roas: Optional[float]


class DisplayContributionOut(BaseModel):
    # What the Display brand contributions cover of `cost` in the range, and what is left (ml-ads-display-contributions
    # S2); `net` is negative when a `full` amount exceeds the spend.
    contribution: float = 0.0
    net: float


class DisplayTotalsOut(DisplayFiguresOut, DisplayContributionOut):
    pass


class DisplayCampaignDayOut(BaseModel):
    day: date
    cost: float
    attributed_amount: float


class DisplayCampaignReportOut(DisplayFiguresOut, DisplayContributionOut):
    advertiser_id: int
    campaign_id: int
    name: Optional[str]
    type: Optional[str]
    goal: Optional[str]
    status: Optional[str]
    start_date: Optional[date]
    end_date: Optional[date]
    days: list[DisplayCampaignDayOut]


class DisplayDayOut(BaseModel):
    day: date
    cost: float


class DisplayReportOut(BaseModel):
    coverage: CoverageOut
    totals: DisplayTotalsOut
    campaigns: list[DisplayCampaignReportOut]
    daily: list[DisplayDayOut]


class AccountLevelOut(BaseModel):
    coverage: CoverageOut
    display: DisplayOut
    brand: BrandOut


class CuponesGrupoOut(BaseModel):
    key: str
    label: str
    amount_seller: float
    amount_total: float
    ventas: int
    unidades: int


class CuponesReportOut(BaseModel):
    desde: date
    hasta: date
    agrupar: Literal["cupon", "tienda", "mla", "campania"]
    amount_seller: float
    amount_total: float
    ventas: int
    unidades: int
    grupos: list[CuponesGrupoOut]


# ── Parsing ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Window:
    date_from: date
    date_to: date


def _unprocessable(field: str, message: str) -> Exception:
    error = api_error(status.HTTP_422_UNPROCESSABLE_CONTENT, ErrorCode.VALIDATION_ERROR, message)
    error.detail["field"] = field
    return error


def window(date_from: date = Query(...), date_to: date = Query(...)) -> Window:
    if date_from > date_to:
        raise _unprocessable("date_from", "date_from must not be after date_to")
    if (date_to - date_from).days + 1 > MAX_DAYS:
        raise _unprocessable("date_to", f"the range is at most {MAX_DAYS} days")
    return Window(date_from, date_to)


def _csv(field: str, raw: Optional[str]) -> Optional[list[str]]:
    """`None` when the parameter is absent; otherwise its non-empty values. A filter that is present but empty is a
    422, never "no filter": it must not silently widen the answer."""
    if raw is None:
        return None
    values = [part.strip() for part in raw.split(",") if part.strip()]
    if not values:
        raise _unprocessable(field, f"{field} is present but has no values")
    if len(values) > MAX_IDS:
        raise _unprocessable(field, f"{field} takes at most {MAX_IDS} values")
    return values


# ── Serialization ────────────────────────────────────────────────


def _money(value: Decimal) -> float:
    return float(round(value, 2))


def _coverage(window_: Window, db: Session) -> CoverageOut:
    got = read.ads_coverage(db, window_.date_from, window_.date_to)

    def days(rows: list[read.CoverageDay]) -> list[CoverageDayOut]:
        return [
            CoverageDayOut(source=d.source, advertiser_id=d.advertiser_id, day=d.day, status=d.status) for d in rows
        ]

    return CoverageOut(
        data_through=got.data_through, missing_days=days(got.missing_days), mismatch_days=days(got.mismatch_days)
    )


def _metrics(row: read.AdsMlaRow | read.AdsProductRow) -> dict:
    return {
        "cost_api": _money(row.cost_api),
        "cost_net": _money(row.cost_net),
        "clicks": row.clicks,
        "prints": row.prints,
        "direct_units": row.direct_units,
        "indirect_units": row.indirect_units,
        "direct_amount": _money(row.direct_amount),
        "indirect_amount": _money(row.indirect_amount),
        "organic_units": row.organic_units,
        "organic_amount": _money(row.organic_amount),
    }


# ── Reads ────────────────────────────────────────────────────────


@router.get("/by-mla", response_model=ByMlaOut)
def get_by_mla(
    w: Window = Depends(window),
    mlas: Optional[str] = Query(None, description="CSV of MLA ids, at most 500"),
    db: Session = Depends(get_db),
) -> ByMlaOut:
    rows = read.ads_by_mla(db, w.date_from, w.date_to, _csv("mlas", mlas))
    return ByMlaOut(
        coverage=_coverage(w, db),
        items=[AdsMlaOut(mla=r.mla, owner_product_id=r.owner_product_id, **_metrics(r)) for r in rows],
    )


@router.get("/by-product", response_model=ByProductOut)
def get_by_product(
    w: Window = Depends(window),
    product_ids: Optional[str] = Query(None, description="CSV of product ids (0 = sin producto), at most 500"),
    db: Session = Depends(get_db),
) -> ByProductOut:
    raw = _csv("product_ids", product_ids)
    try:
        ids = None if raw is None else [int(value) for value in raw]
    except ValueError:
        raise _unprocessable("product_ids", "product_ids takes integers")
    rows = read.ads_by_product(db, w.date_from, w.date_to, ids)
    return ByProductOut(
        coverage=_coverage(w, db),
        products=[AdsProductOut(product_id=r.product_id, mlas_count=r.mlas_count, **_metrics(r)) for r in rows],
    )


@router.get("/account-level", response_model=AccountLevelOut)
def get_account_level(w: Window = Depends(window), db: Session = Depends(get_db)) -> AccountLevelOut:
    got = read.ads_account_level(db, w.date_from, w.date_to)
    display, brand = got.display, got.brand
    return AccountLevelOut(
        coverage=_coverage(w, db),
        display=DisplayOut(
            cost_api=_money(display.cost_api),
            cost_net=_money(display.cost_net),
            prints=display.prints,
            clicks=display.clicks,
            by_campaign=[
                DisplayCampaignOut(
                    campaign_id=c.campaign_id,
                    cost_api=_money(c.cost_api),
                    cost_net=_money(c.cost_net),
                    prints=c.prints,
                    clicks=c.clicks,
                )
                for c in display.by_campaign
            ],
        ),
        brand=BrandOut(cost_informational=_money(brand.cost_informational), prints=brand.prints, clicks=brand.clicks),
    )


def _ratio(value: Optional[Decimal]) -> Optional[float]:
    return None if value is None else float(value)


def _figures(row: read.DisplayFigures) -> dict:
    return dict(
        cost=_money(row.cost),
        prints=row.prints,
        clicks=row.clicks,
        reach=row.reach,
        attributed_amount=_money(row.attributed_amount),
        attributed_units=row.attributed_units,
        ctr=_ratio(row.ctr),
        cpc=_ratio(row.cpc),
        cpm=_ratio(row.cpm),
        roas=_ratio(row.roas),
    )


@router.get("/display", response_model=DisplayReportOut)
def get_display(w: Window = Depends(window), db: Session = Depends(get_db)) -> DisplayReportOut:
    """The Display tab: campaigns by cost (catalog ones with no day in range read zero), totals and daily cost, each
    with what the Display brand contributions cover of it (the Métricas ML board's rule) and the net."""
    got = read.display_report(db, w.date_from, w.date_to)
    covered = contributions.display_contributions(db, w.date_from, w.date_to)
    total = sum(covered.values(), Decimal(0))

    def _net(cost: Decimal, contribution: Decimal) -> dict:
        return dict(contribution=_money(contribution), net=_money(cost - contribution))

    return DisplayReportOut(
        coverage=_coverage(w, db),
        totals=DisplayTotalsOut(**_figures(got.totals), **_net(got.totals.cost, total)),
        campaigns=[
            DisplayCampaignReportOut(
                **_figures(c),
                **_net(c.cost, covered.get((c.advertiser_id, c.campaign_id), Decimal(0))),
                advertiser_id=c.advertiser_id,
                campaign_id=c.campaign_id,
                name=c.name,
                type=c.type,
                goal=c.goal,
                status=c.status,
                start_date=c.start_date,
                end_date=c.end_date,
                days=[
                    DisplayCampaignDayOut(day=d.day, cost=_money(d.cost), attributed_amount=_money(d.attributed_amount))
                    for d in c.days
                ],
            )
            for c in got.campaigns
        ],
        daily=[DisplayDayOut(day=d.day, cost=_money(d.cost)) for d in got.daily],
    )


@cupones_router.get("/cupones", response_model=CuponesReportOut)
def get_cupones(
    desde: date = Query(..., description="Sale day from (accreditation)"),
    hasta: date = Query(..., description="Sale day to (accreditation)"),
    agrupar: Literal["cupon", "tienda", "mla", "campania"] = Query("cupon"),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CuponesReportOut:
    """Cupones tab: spend on seller coupon lines (`type=coupon`) in the range, grouped as asked. Report only."""
    if desde > hasta:
        raise _unprocessable("desde", "desde must not be after hasta")
    if (hasta - desde).days + 1 > MAX_DAYS:
        raise _unprocessable("hasta", f"the range is at most {MAX_DAYS} days")
    store_ids = _locked_store_ids(db, user)
    if store_ids is None:
        _require_every_store(db, user)
    got = cupones.cupones_report(db, desde, hasta, agrupar, store_ids)
    return CuponesReportOut(
        desde=got.desde,
        hasta=got.hasta,
        agrupar=got.agrupar,
        amount_seller=_money(got.amount_seller),
        amount_total=_money(got.amount_total),
        ventas=got.ventas,
        unidades=got.unidades,
        grupos=[
            CuponesGrupoOut(
                key=g.key,
                label=g.label,
                amount_seller=_money(g.amount_seller),
                amount_total=_money(g.amount_total),
                ventas=g.ventas,
                unidades=g.unidades,
            )
            for g in got.grupos
        ],
    )


# ── Coupon campaigns: ML against our sales (ml-coupon-campaigns S1, S8) ─────────────


class CouponCampaignOut(BaseModel):
    campaign_id: int
    ml_id: str
    name: str
    status: Optional[str]
    start_date: Optional[datetime]
    finish_date: Optional[datetime]
    percentage: Optional[float]
    max_discount: Optional[float]
    synced_at: datetime
    ml_used_coupons: Optional[int]
    ml_consumed: Optional[float]
    our_orders: int
    our_amount: float
    diff_orders: Optional[int]
    diff_amount: Optional[float]
    refunded_orders: int
    refunded_amount: float
    range_cuts_campaign: bool
    # What the campaign's coupon contributions (channel `coupon`) cover of `our_amount`: income, so the cost they leave
    # is `net_amount = our_amount - aportes` (ml-coupon-campaigns S3). Null for a TP-Link-only user: no figure of ours.
    aportes: Optional[float]
    net_amount: Optional[float]
    # ML's coupon screen, mirrored: our_orders = "Cantidad de ventas", our_amount = "Presupuesto consumido" (the
    # `coupon_fee` charges), gross = "Ventas brutas", units = "Unidades vendidas", roi = "Retorno de inversión".
    tienda: Optional[str]
    min_purchase: Optional[float]
    gross: float
    units: int
    roi: Optional[float]
    seller_id: Optional[int] = None


class CouponPendingOut(BaseModel):
    order_id: int
    detail_index: int
    item_index: int
    item_id: Optional[str]
    sold_at: datetime
    amount_seller: float
    how: Literal["oldest", "ml_used", "none"]
    campaign_id: Optional[int]
    candidates: list[int]


class CouponSectionRowOut(BaseModel):
    # campaign | sin_asignar | devueltas | pagado_ml | total
    kind: str
    campaign_id: Optional[int]
    amount: float
    orders: int
    units: int
    gross: float


class CouponStoreSectionOut(BaseModel):
    """A store's campaigns plus the explicit rows; they add up to `total`, the store's row of the Cupones tab."""

    tienda: Optional[str]
    rows: list[CouponSectionRowOut]
    total: CouponSectionRowOut


class CouponCampaignsOut(BaseModel):
    desde: date
    hasta: date
    synced_at: Optional[datetime]
    campaigns: list[CouponCampaignOut]
    pending: list[CouponPendingOut]
    por_regla_orders: int
    sin_asignar_orders: int
    devueltas_orders: int
    sections: list[CouponStoreSectionOut]


def _section_row(row: coupon_report.SectionRow) -> CouponSectionRowOut:
    return CouponSectionRowOut(**{**asdict(row), "amount": _money(row.amount), "gross": _money(row.gross)})


class PaidByMlItemOut(BaseModel):
    item_id: str
    title: Optional[str]


class PaidByMlSaleOut(BaseModel):
    order_id: int
    sold_at: datetime  # the payment's accreditation, as every coupon sale is dated
    tienda: Optional[str]  # None: no known store, or items of more than one
    gross: float
    units: int
    items: list[PaidByMlItemOut]


class PaidByMlStoreOut(BaseModel):
    tienda: Optional[str]
    orders: int
    gross: float


class PaidByMlOut(BaseModel):
    desde: date
    hasta: date
    page: int
    page_size: int
    total: int  # the sales of the store asked for, on every page
    stores: list[PaidByMlStoreOut]  # every store the user sees, whatever store is asked
    sales: list[PaidByMlSaleOut]


class CouponPickIn(BaseModel):
    order_id: int
    # -1: a line built from the payment's `coupon_fee` alone (ML never gave the order's discounts), one per item.
    detail_index: int = Field(ge=-1)
    item_index: int = Field(ge=0)
    campaign_id: Optional[int] = None


class CouponPickOut(BaseModel):
    how: Literal["manual", "none"]
    campaign_id: Optional[int]


def _opt_money(value: Optional[Decimal]) -> Optional[float]:
    return None if value is None else _money(Decimal(value))


def _tp_unconfigured() -> Exception:
    return api_error(
        status.HTTP_503_SERVICE_UNAVAILABLE, ErrorCode.MISSING_CONFIGURATION, "La tienda TP-Link no está configurada"
    )


def _require_every_store(db: Session, user: Usuario) -> None:
    """A coupon read without the TP-Link lock covers every store, with the aportes and the net: it needs all of ML Ads
    (`ml_ads.ver` and `ml_metricas.ver_ganancia`). `tplink.solo` is granted per user, not with the TP-Link role, so
    `ml_ads.ver_cupones` alone without the lock fails closed (403) instead of opening every store."""
    svc = PermisosService(db)
    for codigo in (PERMISO_ML_ADS, PERMISO_GANANCIA):
        if not svc.tiene_permiso(user, codigo):
            raise api_error(
                status.HTTP_403_FORBIDDEN,
                ErrorCode.INSUFFICIENT_PERMISSIONS,
                f"Sin el límite a la tienda TP-Link, ver los cupones requiere el permiso: {codigo}",
            )


def _locked_store_ids(db: Session, user: Usuario) -> Optional[set[int]]:
    """The store ids a TP-Link-only user is locked to (the `tplink` clave); None for everyone else. Fails closed (503)
    when the TP-Link store is not configured."""
    if not tplink_solo.es_tplink_solo(db, user):
        return None
    try:
        return {int(store_id) for store_id in require_store_ids_for_clave(db, TPLINK_CLAVE)}
    except StoreClaveNotConfigured:
        raise _tp_unconfigured()


def _locked_tienda(db: Session, user: Usuario) -> Optional[str]:
    """The store a TP-Link-only user is locked to (the `tplink` clave's name); None for everyone else. Fails closed
    (503) when the TP-Link store is not configured or has no name."""
    if not tplink_solo.es_tplink_solo(db, user):
        return None
    try:
        ids = require_store_ids_for_clave(db, TPLINK_CLAVE)
    except StoreClaveNotConfigured:
        raise _tp_unconfigured()
    name = coupon_report.store_names(db).get(int(ids[0]))
    if name is None:
        raise _tp_unconfigured()
    return name


@cupones_router.get("/cupones/campanias", response_model=CouponCampaignsOut)
def get_coupon_campaigns(
    desde: date = Query(..., description="Sale day from (accreditation)"),
    hasta: date = Query(..., description="Sale day to (accreditation)"),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CouponCampaignsOut:
    """Each stored seller coupon campaign live in the range: ML's used coupons and consumed budget (as the worker last
    stored them) next to the range's seller-funded sales attributed to it, and the difference (ours minus ML's); what
    its coupon aportes cover of that cost and the net it leaves. Per store, the campaign rows plus the explicit rows
    (`sections`) add up to the store's row of the Cupones tab (`GET /cupones?agrupar=tienda`). The range's lines the
    tie-break decided (`ml_used`: ML's used-coupon count; `oldest`: no ML count) or with no campaign come apart, for a
    manual pick. A TP-Link-only user (`tplink.solo`)
    sees only the TP-Link store's campaigns and lines, without the aportes nor the net. Report only."""
    if desde > hasta:
        raise _unprocessable("desde", "desde must not be after hasta")
    if (hasta - desde).days + 1 > MAX_DAYS:
        raise _unprocessable("hasta", f"the range is at most {MAX_DAYS} days")
    tienda = _locked_tienda(db, user)
    if tienda is None:
        _require_every_store(db, user)
    got = coupon_report.campaigns_report(db, desde, hasta, tienda)
    # The aportes and the net are ours: never for a TP-Link-only user, and only with ver_ganancia.
    propias = tienda is None and PermisosService(db).tiene_permiso(user, PERMISO_GANANCIA)
    return CouponCampaignsOut(
        desde=got.desde,
        hasta=got.hasta,
        synced_at=got.synced_at,
        campaigns=[
            CouponCampaignOut(
                **{
                    **asdict(c),
                    "percentage": None if c.percentage is None else float(c.percentage),
                    "max_discount": _opt_money(c.max_discount),
                    "ml_consumed": _opt_money(c.ml_consumed),
                    "our_amount": _money(c.our_amount),
                    "diff_amount": _opt_money(c.diff_amount),
                    "refunded_amount": _money(c.refunded_amount),
                    "aportes": _money(c.aportes) if propias else None,
                    "net_amount": _money(c.net_amount) if propias else None,
                    "min_purchase": _opt_money(c.min_purchase),
                    "gross": _money(c.gross),
                    "roi": None if c.roi is None else float(c.roi),
                }
            )
            for c in got.campaigns
        ],
        pending=[
            CouponPendingOut(
                **{**asdict(p), "amount_seller": _money(p.amount_seller), "candidates": list(p.candidates)}
            )
            for p in got.pending
        ],
        por_regla_orders=got.por_regla_orders,
        sin_asignar_orders=got.sin_asignar_orders,
        devueltas_orders=got.devueltas_orders,
        sections=[
            CouponStoreSectionOut(
                tienda=section.tienda, rows=[_section_row(r) for r in section.rows], total=_section_row(section.total)
            )
            for section in got.sections
        ],
    )


@cupones_router.get("/cupones/pagados-ml", response_model=PaidByMlOut)
def get_coupons_paid_by_ml(
    desde: date = Query(..., description="Sale day from (accreditation)"),
    hasta: date = Query(..., description="Sale day to (accreditation)"),
    tienda: Optional[str] = Query(None, max_length=100, description="Only this store's sales"),
    sin_tienda: bool = Query(False, description="Only the sales whose store is not known (wins over `tienda`)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaidByMlOut:
    """The sales of the campaigns table's "Cupón pagado por ML" row (a coupon with no `coupon_fee`), newest first: order,
    day, publications, store and gross. With no store filter, every sale. A TP-Link-only user (`tplink.solo`) gets only
    the TP-Link store's, never one of unknown store, whatever it asks. Report only."""
    if desde > hasta:
        raise _unprocessable("desde", "desde must not be after hasta")
    if (hasta - desde).days + 1 > MAX_DAYS:
        raise _unprocessable("hasta", f"the range is at most {MAX_DAYS} days")
    only = _locked_tienda(db, user)
    if only is None:
        _require_every_store(db, user)
    got = ml_paid.ml_paid_detail(
        db, desde, hasta, only=only, tienda=tienda, sin_tienda=sin_tienda, page=page, page_size=page_size
    )
    return PaidByMlOut(
        desde=desde,
        hasta=hasta,
        page=page,
        page_size=page_size,
        total=got.total,
        stores=[PaidByMlStoreOut(tienda=s.tienda, orders=s.orders, gross=_money(s.gross)) for s in got.stores],
        sales=[PaidByMlSaleOut(**{**asdict(s), "gross": _money(s.gross)}) for s in got.sales],
    )


@router.post(
    "/cupones/asignaciones",
    response_model=CouponPickOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permiso(PERMISO_APORTES))],
)
def pick_coupon_campaign(
    body: CouponPickIn, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> CouponPickOut:
    """A manual pick of a seller-funded coupon line's campaign (owner S8). A line several campaigns match (a tie-break gave
    it one) takes another of them; a line with none takes any stored campaign; `campaign_id: null` puts it back
    to "Sin asignar". Each pick is a new row with who and when (the audit trail)."""
    try:
        got = coupon_report.pick(
            db,
            (body.order_id, body.detail_index, body.item_index),
            body.campaign_id,
            int(user.id),
            _locked_tienda(db, user),
        )
    except coupon_report.LineNotFound:
        raise api_error(
            status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, "no seller-funded coupon line with that key"
        ) from None
    except coupon_report.PickRefused:
        raise _unprocessable("campaign_id", "that campaign is not one this line may take") from None
    return CouponPickOut(how=got.how, campaign_id=got.campaign_id)


# ── Brand contributions (ml-ads-brand-contribution) ─────────────


class ContributionIn(BaseModel):
    """`percentage`: 0 < value <= 100. `fixed_amount`: money > 0 with its `settlement` (S6). Both with at most two
    decimals (S4). `channel` defaults to Product Ads, which needs `campaign_id`; a Display one without it covers the
    advertiser's whole Display account (ml-ads-display-contributions S2). A `coupon` one names a stored seller coupon
    campaign (`campaign_id`) and its seller as `advertiser_id` (ml-coupon-campaigns S3)."""

    channel: Literal["product_ads", "display", "coupon"] = "product_ads"
    advertiser_id: int
    campaign_id: Optional[int] = None
    kind: Literal["percentage", "fixed_amount"]
    value: Decimal = Field(gt=0, max_digits=16, decimal_places=2)
    date_from: date
    date_to: date
    settlement: Optional[Literal["full", "refund_difference"]] = None
    # Mandatory when saved and picked from GET /marcas (ml-ads-aportes-robust S1); optional here so the preview answers
    # while the form is still being filled. The service reports a missing or unknown brand on `brand`.
    brand: Optional[str] = Field(None, max_length=120)
    note: Optional[str] = Field(None, max_length=1000)
    # S2: a fixed amount typed with IVA is stored sin IVA, converted once (`iva.amount_without_iva`).
    iva_included: bool = False
    # S3: a `full` amount above the range spend is saved only with this set.
    confirm_over_spend: bool = False

    @model_validator(mode="after")
    def _bounds(self) -> "ContributionIn":
        if self.iva_included and self.kind != "fixed_amount":
            raise ValueError("only a fixed amount can be typed with IVA; a percentage has no IVA to take off")
        if self.kind == "percentage" and self.value > 100:
            raise ValueError("a percentage is at most 100")
        if (self.kind == "fixed_amount") != (self.settlement is not None):
            raise ValueError("a fixed amount says how it settles (full or refund_difference); a percentage does not")
        if self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        if self.channel == "product_ads" and self.campaign_id is None:
            raise ValueError("a Product Ads contribution names its campaign_id; only Display covers a whole account")
        if self.channel == "coupon" and self.campaign_id is None:
            raise ValueError("a coupon contribution names its coupon campaign_id; only Display covers a whole account")
        return self


class ContributionOut(BaseModel):
    id: int
    channel: str
    advertiser_id: int
    campaign_id: Optional[int]  # None: the whole Display account
    kind: str
    value: float
    date_from: date
    date_to: date
    settlement: Optional[str] = None
    brand: Optional[str] = None
    note: Optional[str] = None
    created_by_id: int
    updated_by_id: int
    created_at: datetime
    updated_at: datetime


class ContributionSavedOut(ContributionOut):
    # S4: what to tell whoever saved it, without stopping them (a range ending after the last day with ads data).
    warnings: list[str] = []


class ContributionRowOut(ContributionOut):
    """One aporte of the "Por aporte" view (Stitch 55853ac1)."""

    advertiser_name: Optional[str] = None
    campaign_name: Optional[str] = None  # None: unnamed in the catalog, or the whole Display account
    covered: float  # what it covers of the requested range, on its channel's rule (as Métricas ML subtracts it)
    # "Cargado": from the aporte's auditoria rows; one loaded before aportes were audited shows its own creator.
    loaded_by: Optional[str] = None
    loaded_at: datetime
    edited_by: Optional[str] = None
    edited_at: Optional[datetime] = None


class ContributionTotalsOut(BaseModel):
    # The range's costs the tiles divide by, on the same base as each row's `covered`.
    product_ads_cost: float
    display_cost: float
    no_campaign_cost: float  # Product Ads item rows with no campaign: no aporte can cover them


class ContributionsViewOut(BaseModel):
    contributions: list[ContributionRowOut]
    totals: ContributionTotalsOut


class HistoryEventOut(BaseModel):
    action: str  # created | edited | deleted
    user: Optional[str] = None
    at: datetime
    before: Optional[dict] = None  # the aporte as it was (edited, deleted)
    after: Optional[dict] = None  # the aporte as it was left (created, edited)


class HistoryOut(BaseModel):
    events: list[HistoryEventOut]


class CampaignOut(BaseModel):
    advertiser_id: int
    campaign_id: int
    advertiser_name: Optional[str] = None  # None: an advertiser without a known name
    name: Optional[str] = None
    status: Optional[str] = None
    # The campaign's `ml_ads_item_days.cost` over the requested range: the base the contributions and the Métricas ML
    # board use (ml-ads-aportes-robust S7), so `cost - contribution` is the board's net.
    cost: float
    # What the contributions cover of the range: the Métricas ML board's rule over the same item rows.
    contribution: float
    contributions: list[ContributionOut]


class PreviewOut(BaseModel):
    spend: float  # the campaign's cost over the contribution's range
    counted: float  # what Métricas ML would subtract less
    net: float  # spend - counted; negative when a `full` amount exceeds the spend
    warnings: list[str] = []  # the same warnings saving it would answer
    # The last day with ads data of the contribution's channel and advertiser (None while nothing is closed), so a
    # form can say in its own words that the range reaches past it (ml-ads-aportes-robust S4).
    data_through: Optional[date] = None
    # Saving it needs `confirm_over_spend` (S3): a `full` amount above the range spend, none spent yet included.
    over_spend: bool = False


class CampaignsOut(BaseModel):
    campaigns: list[CampaignOut]


def _contribution_out(row: MlAdsCampaignContribution) -> ContributionOut:
    return ContributionOut(
        id=row.id,
        channel=row.channel,
        advertiser_id=row.advertiser_id,
        campaign_id=row.campaign_id,
        kind=row.kind,
        value=_money(row.value),
        date_from=row.date_from,
        date_to=row.date_to,
        settlement=row.settlement,
        brand=row.brand,
        note=row.note,
        created_by_id=row.created_by_id,
        updated_by_id=row.updated_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _data(body: ContributionIn) -> contributions.ContributionData:
    fields = body.model_dump(exclude={"iva_included", "confirm_over_spend"})
    if body.iva_included:
        fields["value"] = amount_without_iva(body.value)
    return contributions.ContributionData(**fields)


def _saved(db: Session, row: MlAdsCampaignContribution, data: contributions.ContributionData) -> ContributionSavedOut:
    return ContributionSavedOut(**_contribution_out(row).model_dump(), warnings=contributions.save_warnings(db, data))


def _not_found(contribution_id: int) -> Exception:
    return api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, f"contribution {contribution_id} does not exist")


_manage = [Depends(require_permiso(PERMISO_APORTES))]


@router.get("/campaigns", response_model=CampaignsOut)
def get_campaigns(w: Window = Depends(window), db: Session = Depends(get_db)) -> CampaignsOut:
    rows = contributions.list_campaigns(db, w.date_from, w.date_to)
    return CampaignsOut(
        campaigns=[
            CampaignOut(
                advertiser_id=r.campaign.advertiser_id,
                campaign_id=r.campaign.campaign_id,
                advertiser_name=contributions.ADVERTISER_NAMES.get(r.campaign.advertiser_id),
                name=r.campaign.name,
                status=r.campaign.status,
                cost=_money(r.cost),
                contribution=_money(r.contribution),
                contributions=[_contribution_out(c) for c in r.contributions],
            )
            for r in rows
        ]
    )


@router.get("/contributions", response_model=ContributionsViewOut)
def get_contributions(w: Window = Depends(window), db: Session = Depends(get_db)) -> ContributionsViewOut:
    view = contributions.list_contributions(db, w.date_from, w.date_to)
    return ContributionsViewOut(
        contributions=[
            ContributionRowOut(
                **_contribution_out(r.contribution).model_dump(),
                advertiser_name=contributions.ADVERTISER_NAMES.get(r.contribution.advertiser_id),
                campaign_name=r.campaign_name,
                covered=_money(r.covered),
                loaded_by=r.loaded_by,
                loaded_at=r.loaded_at,
                edited_by=r.edited_by,
                edited_at=r.edited_at,
            )
            for r in view.rows
        ],
        totals=ContributionTotalsOut(
            product_ads_cost=_money(view.product_ads_cost),
            display_cost=_money(view.display_cost),
            no_campaign_cost=_money(view.no_campaign_cost),
        ),
    )


@router.get("/contributions/{contribution_id}/history", response_model=HistoryOut)
def get_contribution_history(contribution_id: int, db: Session = Depends(get_db)) -> HistoryOut:
    events = contributions.history(db, contribution_id)
    if events is None:
        raise _not_found(contribution_id)
    return HistoryOut(events=[HistoryEventOut(**asdict(e)) for e in events])


@router.get("/contributions/preview", response_model=PreviewOut)
def preview_contribution(body: Annotated[ContributionIn, Query()], db: Session = Depends(get_db)) -> PreviewOut:
    data = _data(body)
    result = contributions.preview(db, data)
    through = contributions.data_through(db, data.channel, data.advertiser_id)
    return PreviewOut(
        spend=_money(result.spend),
        counted=_money(result.counted),
        net=_money(result.spend - result.counted),
        warnings=contributions.save_warnings(db, data, through),
        data_through=through,
        over_spend=contributions.exceeds_spend(data, result.spend),
    )


@router.post(
    "/contributions", response_model=ContributionSavedOut, status_code=status.HTTP_201_CREATED, dependencies=_manage
)
def create_contribution(
    body: ContributionIn, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> ContributionSavedOut:
    data = _data(body)
    try:
        row = contributions.create(db, data, user.id, confirm_over_spend=body.confirm_over_spend)
        return _saved(db, row, data)
    except contributions.ContributionError as exc:
        db.rollback()
        raise _unprocessable(exc.field, str(exc))


@router.put("/contributions/{contribution_id}", response_model=ContributionSavedOut, dependencies=_manage)
def update_contribution(
    contribution_id: int,
    body: ContributionIn,
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ContributionSavedOut:
    data = _data(body)
    try:
        row = contributions.update(db, contribution_id, data, user.id, confirm_over_spend=body.confirm_over_spend)
    except contributions.ContributionError as exc:
        db.rollback()
        raise _unprocessable(exc.field, str(exc))
    if row is None:
        raise _not_found(contribution_id)
    return _saved(db, row, data)


@router.delete("/contributions/{contribution_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=_manage)
def delete_contribution(
    contribution_id: int, user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    if not contributions.delete(db, contribution_id, user.id):
        raise _not_found(contribution_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
