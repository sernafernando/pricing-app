"""The KPI strip as the API serializes it, shared by every screen that shows Métricas' numbers.

`build_kpis` turns the Board's `Kpis` into the response model: the Métricas board (`/ml-metricas/board`) and the
Publicaciones strip (`/ml-publications/view/kpis`) both call it, so they answer the same figures for the same set
and period. Without `can_see_margin` the profit figures (Total Gauss, markup) come back empty.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field

from app.services.ml_ads.iva import ads_cost_net_of_iva
from app.services.ml_daily_metrics import board


# The KPI daily series holds one entry per day of the period: an unbounded
# range would build millions of them in memory. One year (a leap year
# included) is the most the screen offers ("3m" preset, custom ranges).
MAX_PERIOD_DAYS = 366
# Sane ends for the period AND its comparison period (a year back, or the
# same length back), so the date arithmetic can never underflow/overflow.
MIN_BOARD_DATE = date(2001, 1, 1)
MAX_BOARD_DATE = date(2100, 12, 31)


class BoardPeriod(BaseModel):
    date_from: date
    date_to: date
    prev_from: date
    prev_to: date


class KpiMoney(BaseModel):
    value: Optional[float] = None
    delta_pct: Optional[float] = None
    series: Optional[List[float]] = None


class KpiUnits(BaseModel):
    value: int
    delta_pct: Optional[float] = None
    series: List[int]


class KpiRatio(BaseModel):
    value: Optional[float] = None
    delta_pct: Optional[float] = None


class KpiTicket(KpiRatio):
    """Facturado per operation; a day without operations has no ticket (null, never 0)."""

    series: List[Optional[float]]


class KpiMarkup(BaseModel):
    value: Optional[float] = None
    delta_pp: Optional[float] = None
    series: Optional[List[Optional[float]]] = None


class KpiShare(BaseModel):
    value: int
    of_total: int


class KpiAgeing(BaseModel):
    """Ageing of the filtered rows (days since the last sale, or since the
    publication started if it never sold). The three buckets split ALL the
    rows with an ageing and drive the card's bar: up to 30 days, 31 to 60
    days, over 60 days (the "Ageing > 60d" alert)."""

    avg_days: Optional[float] = None
    up_to_30: int
    from_31_to_60: int
    over_60: int


class KpiCoverageDay(BaseModel):
    source: str
    advertiser_id: int
    day: date
    status: Optional[str] = None  # null: the day was never fetched


class KpiCoverage(BaseModel):
    """What the ads ledger admits about the range. A missing day is NOT zero spend; `available` is whether any
    trusted day exists at all, `data_through` the last day of the trusted run from the oldest ledgered day."""

    available: bool
    data_through: Optional[date] = None
    missing_days: List[KpiCoverageDay]
    mismatch_days: List[KpiCoverageDay]


class KpiDisplaySpend(BaseModel):
    """`cost_api` ML's gross Display cost; `cost_net` what comes off the totals: net of IVA and of `contribution`, the
    Display brand contributions covering part of it (ml-ads-display-contributions S2)."""

    cost_api: float
    cost_net: float
    subtracted: bool
    contribution: float = 0.0


class KpiBrandSpend(BaseModel):
    """Brand Ads' stored cost (measured all zero on 2026-10-08, Engram #2307: no IVA basis to apply)."""

    cost: float
    subtracted: bool


class KpiAccountLevel(BaseModel):
    display: KpiDisplaySpend
    brand: KpiBrandSpend


class KpiAdsUnattributed(BaseModel):
    """Spend no row owns, present only in the unfiltered view. `sin_producto_cost` (Product Ads of MLAs no
    product owns) already rides on the "sin producto" row; the account level only comes off the totals, and only
    where `subtracted` says so."""

    sin_producto_cost: float
    account_level: KpiAccountLevel


class KpiAdsWaterfall(BaseModel):
    """The "Publicidad restada" card of Métricas ML (Stitch 5736acfc): what the board subtracted, line by line, on its
    own basis (net of IVA), so the lines add up to `total` (= `KpiAds.subtracted_total`) to the cent.

    `product_ads_publications + product_ads_sin_producto - product_ads_contribution = product_ads_net`;
    `display_gross - display_contribution = display_net`; `total = product_ads_net (+ display_net + brand when
    account_subtracted)`. `no_campaign` is the part of the Product Ads on item rows with no campaign, which no aporte
    can cover. The "sin producto" and account-level lines are null under a filter or a PM scope (no row owns them)."""

    product_ads_publications: float
    product_ads_sin_producto: Optional[float] = None
    product_ads_contribution: float
    product_ads_net: float
    no_campaign: float
    display_gross: Optional[float] = None
    display_contribution: Optional[float] = None
    display_net: Optional[float] = None
    brand: Optional[float] = None
    account_subtracted: bool
    total: float


class KpiAds(BaseModel):
    """Product Ads of the KPI rows (only with `restar_publicidad` and `ver_ganancia`). Informational context:
    the ratios use the API cost basis and are never linked to specific sales; `cost_total` is ML's gross cost net
    of IVA, `contribution` the brand contributions covering part of it, and `subtracted_total` the amount actually
    subtracted from `total_gauss` and `markup` (Product Ads net of `contribution`, plus Display and Brand under
    `todo`). A zero denominator gives null."""

    cost_total: float
    cost_api: float
    impressions: int
    clicks: int
    direct_amount: float
    indirect_amount: float
    direct_units: int
    indirect_units: int
    organic_units: int
    organic_amount: float
    acos_pct: Optional[float] = None
    roas: Optional[float] = None
    tacos_pct: Optional[float] = None
    cpc: Optional[float] = None
    ctr_pct: Optional[float] = None
    # "mla" | "todo": the position asked for and the one the view could apply (a filtered or PM-scoped view
    # cannot carry account-level spend, so "todo" is applied as "mla" there).
    requested: str = "mla"
    applied: str = "mla"
    subtracted_total: float = 0.0
    # The brand contributions covering part of `cost_api` (ml-ads-brand-contribution S9): `cost_total` stays ML's
    # gross cost while `subtracted_total` (and Total Gauss) are net of them.
    contribution: float = 0.0
    # The part of `cost_api` on item rows with no campaign, which no contribution can cover (ml-ads-aportes-robust S8).
    no_campaign: float = 0.0
    coverage: Optional[KpiCoverage] = None
    unattributed: Optional[KpiAdsUnattributed] = None
    waterfall: Optional[KpiAdsWaterfall] = None


class BoardKpis(BaseModel):
    units: KpiUnits
    gross: KpiMoney
    total_gauss: KpiMoney
    markup: KpiMarkup
    # Rows with sales in the period / all rows: products, or publications
    # when the board is grouped by publication.
    rows_with_sales: KpiShare
    ageing: KpiAgeing


class KpiTp(BaseModel):
    """ "Costos TP" ON: the known Total TP of the TP store group's operations (null when none has a TP cost) and
    how many of their sold lines lack a TP cost (incomplete, never counted as 0)."""

    value: Optional[float] = None
    incompletos: int = 0
    # `value` plus the coupon aportes of those same operations (owner 30/12): only when there are any, and for
    # `tplink.solo` only with the coupons' permission (the router).
    con_cupones: Optional[float] = Field(default=None, exclude_if=lambda value: value is None)


class SellInOutFigures(BaseModel):
    """Sell out of a board row or of the KPI strip (sell-in-sell-out T11, Costo SI T3 D1, see `board.ConSo`):
    what it adds (ARS), how many sold lines have a USD sell out without its rate yet (`sell_out` leaves them out,
    never counts them as 0) or with an estimated one, and the figures WITH it next to the ones without. No sell in nor
    cost with sell in: `costo` is the frozen cost, costo SI. The keys keep their names (Q4), the meaning is D1's
    (`board.ConSo`): `total_gauss` = Total Gauss + sell out ("Total Gauss c/ SO") and `markup_pct` = the markup c/ SO
    (`so.markup_con_so`). `costo` and `markup_pct` are null with "Costos TP" ON (the markup's cost is then the TP
    one). A figure that does not apply (no sold line with a sell out) is null: the cell shows empty, not 0."""

    sell_out: Optional[float] = None
    sell_out_pendientes: int
    sell_out_estimados: int
    costo: Optional[float] = None
    total_gauss: Optional[float] = None
    markup_pct: Optional[float] = None


def sell_in_out_of(x: Union[board.Row, board.Kpis]) -> Optional[SellInOutFigures]:
    """The sell out figures of a row or the strip; None with `sell_in_out` OFF."""
    if x.sell_out is None:
        return None
    return SellInOutFigures(
        # A pending sell out has a line but no known ARS yet: it stays 0 next to its pending count. The strip's sell
        # out also applies with only a monto total campaign's amount no row carries (`board.Board.remanente`).
        sell_out=(round_money(x.sell_out) if x.sell_out_lineas or board.ConSo.remanente(x) is not None else None),
        sell_out_pendientes=x.sell_out_pendientes,
        sell_out_estimados=x.sell_out_estimados,
        costo=None if x.m_sell_out is None else round_money(x.costo),
        total_gauss=None if x.total_gauss_so is None else round_money(x.total_gauss_so),
        markup_pct=round_pp(x.markup_so),
    )


class CuponesFigures(BaseModel):
    """The coupon campaigns' figures of a board row or of the KPI strip (ml-coupon-campaigns S4, S5b, see
    `board.ConCupones`): what their aportes add (`cupon_aportes`, income), the total c/ SO y cupones (`total_gauss` =
    Total Gauss + sell out + aportes; Total Gauss already has the seller-funded coupon taken off) and its markup
    (`markup_pct`, null without a cost)."""

    cupon_aportes: float
    total_gauss: float
    markup_pct: Optional[float] = None


class KpiCupones(CuponesFigures):
    """The strip's coupon figures: also what the seller-funded coupons cost in the sales Total Gauss sums
    (`cupon_costo`, 0 with none) and the part of it no aporte covers (`a_cargo_nuestro`, null when there is none).
    Both are told only: Total Gauss already has the coupon taken off, so no figure subtracts them again."""

    cupon_costo: float
    a_cargo_nuestro: Optional[float] = None
    # The total and the markup against the same figures of the comparison period (its own sell out and aportes); null when
    # those are unknown or there is no coupon in the period.
    total_gauss_delta_pct: Optional[float] = None
    markup_delta_pp: Optional[float] = None


class KpiCuponesTp(BaseModel):
    """The coupons of a `tplink.solo` board (owner 30/12: "s.o no aplica está correcto pero cupones sí"): who pays them
    and the markup with the aportes. Every figure is over Total TP and its cost, never over Total Gauss, and none adds the
    sell out. The total with them is `KpiTp.con_cupones`."""

    cupon_aportes: float
    a_cargo_nuestro: Optional[float] = None
    markup_pct: Optional[float] = None
    markup_delta_pp: Optional[float] = None


def kpi_cupones_tp_of(k: board.Kpis) -> Optional[KpiCuponesTp]:
    """The coupon figures of a board locked to the TP stores with "Costos TP" on: there `mtg` and `costo` are the TP
    ones."""
    figures = kpi_cupones_of(k)
    if figures is None:
        return None
    markup = board.markup_of(k.mtg + k.m_cupon_aportes, k.costo)
    before = None
    if k.prev_mtg is not None and k.prev_m_cupon_aportes is not None:
        before = board.markup_of(k.prev_mtg + k.prev_m_cupon_aportes, k.prev_costo)
    return KpiCuponesTp(
        cupon_aportes=figures.cupon_aportes,
        a_cargo_nuestro=figures.a_cargo_nuestro,
        markup_pct=round_pp(markup),
        markup_delta_pp=_delta_pp(markup, before),
    )


def _delta_pp(now: Any, before: Any) -> Optional[float]:
    return None if now is None or before is None else round_pp(now - before)


def kpi_cupones_of(k: board.Kpis) -> Optional[KpiCupones]:
    """The coupon figures of the strip; None without them. What is left under $ 1 is the cents the aportes lose when
    they are spread over the sales, not a cost of ours."""
    figures = cupones_of(k)
    if figures is None or k.cupon_costo is None:
        return None
    rest = k.cupon_costo - k.cupon_aportes
    return KpiCupones(
        **figures.model_dump(),
        cupon_costo=round_money(k.cupon_costo),
        a_cargo_nuestro=round_money(rest) if rest >= 1 else None,
        total_gauss_delta_pct=delta_pct(k.total_gauss_cupones, k.prev_total_gauss_cupones),
        markup_delta_pp=_delta_pp(k.markup_cupones, k.prev_markup_cupones),
    )


def cupones_of(x: Union[board.Row, board.Kpis]) -> Optional[CuponesFigures]:
    """The coupon figures of a row or the strip; None with `sell_in_out` OFF."""
    if x.cupon_aportes is None:
        return None
    return CuponesFigures(
        cupon_aportes=round_money(x.cupon_aportes),
        total_gauss=round_money(x.total_gauss_cupones),
        markup_pct=round_pp(x.markup_cupones),
    )


class BoardKpisWithAds(BoardKpis):
    """The Métricas board's strip: the shared one plus the ads block (null with the toggle OFF), Total TP (null
    with "Costos TP" OFF) and sell out (null without the profit view). Publicaciones keeps `BoardKpis`,
    so its strip never carries those fields."""

    ads: Optional[KpiAds] = None
    total_tp: Optional[KpiTp] = None
    sell_in_out: Optional[SellInOutFigures] = None
    # Coupon campaigns (ml-coupon-campaigns S5b): null without the profit view.
    cupones: Optional[KpiCupones] = None
    # `tplink.solo` with the coupons' permission only, in place of `cupones`.
    cupones_tp: Optional[KpiCuponesTp] = Field(default=None, exclude_if=lambda value: value is None)
    # `tplink.solo` only: the TP cost of the period (the router's `_costo_tp`); absent for everyone else.
    costo_tp: Optional[float] = Field(default=None, exclude_if=lambda value: value is None)
    # Always present: packs or lone orders with a sale (`board.Board._operations`), Facturado per operation and
    # units per operation, whose values (and deltas) are null, never 0, when there is nothing to divide by.
    operations: KpiUnits
    ticket: KpiTicket
    units_per_sale: KpiRatio


def round_money(value) -> Optional[float]:
    return None if value is None else round(float(value), 2)


def round_pp(value) -> Optional[float]:
    return None if value is None else round(float(value), 1)


def delta_pct(now, before) -> Optional[float]:
    """The change against `before`, over its size: from a loss (`before` < 0) a better figure is still a rise."""
    if not before:
        return None
    return round((float(now) - float(before)) / abs(float(before)) * 100, 1)


def _ratio(numerator: Any, denominator: Any, scale: int = 1) -> Optional[float]:
    return round(float(numerator) * scale / float(denominator), 2) if denominator else None


def _kpi_ads(a: board.AdsKpis, gross: Any) -> KpiAds:
    attributed = a.direct_amount + a.indirect_amount
    return KpiAds(
        cost_total=round_money(a.cost_total),
        cost_api=round_money(a.cost_api),
        impressions=a.prints,
        clicks=a.clicks,
        direct_amount=round_money(a.direct_amount),
        indirect_amount=round_money(a.indirect_amount),
        direct_units=a.direct_units,
        indirect_units=a.indirect_units,
        organic_units=a.organic_units,
        organic_amount=round_money(a.organic_amount),
        acos_pct=_ratio(a.cost_api, attributed, 100),
        roas=_ratio(attributed, a.cost_api),
        tacos_pct=_ratio(a.cost_api, gross, 100),
        cpc=_ratio(a.cost_api, a.clicks),
        ctr_pct=_ratio(a.clicks, a.prints, 100),
        requested=a.requested,
        applied=a.applied,
        subtracted_total=round_money(a.subtracted_total),
        contribution=round_money(a.contribution),
        no_campaign=round_money(a.no_campaign),
        coverage=KpiCoverage(
            available=a.coverage.available,
            data_through=a.coverage.data_through,
            missing_days=[KpiCoverageDay.model_validate(d, from_attributes=True) for d in a.coverage.missing_days],
            mismatch_days=[KpiCoverageDay.model_validate(d, from_attributes=True) for d in a.coverage.mismatch_days],
        ),
        unattributed=_kpi_unattributed(a.unattributed),
        waterfall=_kpi_waterfall(a),
    )


def _kpi_waterfall(a: board.AdsKpis) -> KpiAdsWaterfall:
    """Each line from the figures the board subtracted (`cents` already applied there), so differences are exact:
    the aporte lines are gross minus net, never a separate rounding."""
    u = a.unattributed
    sin_producto = board.cents(ads_cost_net_of_iva(u.sin_producto_api, board.ADS_SOURCE)) if u else None
    lines = dict(
        product_ads_publications=a.cost_total - (sin_producto or 0),
        product_ads_sin_producto=sin_producto,
        product_ads_contribution=a.cost_total - a.net,
        product_ads_net=a.net,
        no_campaign=board.cents(ads_cost_net_of_iva(a.no_campaign, board.ADS_SOURCE)),
        account_subtracted=bool(u and u.subtracted),
        total=a.subtracted_total,
    )
    if u is not None:
        account = u.account_level
        display_gross = board.cents(ads_cost_net_of_iva(account.display_api, "display"))
        brand = board.cents(account.brand)
        # The board subtracts the account level as ONE rounded sum; Display net is that sum minus Brand Ads, so the
        # lines add up to `total` even if Brand Ads ever carried sub-cent amounts.
        display_net = board.cents(account.display_net + account.brand) - brand
        lines.update(
            display_gross=display_gross,
            display_contribution=display_gross - display_net,
            display_net=display_net,
            brand=brand,
        )
    return KpiAdsWaterfall(**{k: (v if isinstance(v, bool) else round_money(v)) for k, v in lines.items()})


def _kpi_unattributed(u: Optional[board.AdsUnattributed]) -> Optional[KpiAdsUnattributed]:
    if u is None:
        return None
    account = u.account_level
    return KpiAdsUnattributed(
        sin_producto_cost=round_money(u.sin_producto_cost),
        account_level=KpiAccountLevel(
            display=KpiDisplaySpend(
                cost_api=round_money(account.display_api),
                cost_net=round_money(account.display_net),
                subtracted=u.subtracted,
                contribution=round_money(account.display_contribution),
            ),
            brand=KpiBrandSpend(cost=round_money(account.brand), subtracted=u.subtracted),
        ),
    )


def build_kpis(k: board.Kpis, can_see_margin: bool) -> BoardKpis:
    """The KPI strip as the API serializes it. Public: Publicaciones' strip (`/ml-publications/view/kpis`) uses
    it too, so both screens answer the same figures; without `can_see_margin` the profit ones are null."""
    markup = board.markup_of(k.mtg, k.costo)
    markup_prev = board.markup_of(k.prev_mtg, k.prev_costo)
    return BoardKpis(
        units=KpiUnits(value=k.units, delta_pct=delta_pct(k.units, k.prev_units), series=k.series_units),
        gross=KpiMoney(
            value=round_money(k.gross),
            delta_pct=delta_pct(k.gross, k.prev_gross),
            series=[round_money(v) for v in k.series_gross],
        ),
        total_gauss=(
            KpiMoney(
                value=round_money(k.tg),
                delta_pct=delta_pct(k.tg, k.prev_tg),
                series=[round_money(v) for v in k.series_tg],
            )
            if can_see_margin
            else KpiMoney()
        ),
        markup=(
            KpiMarkup(
                value=round_pp(markup),
                delta_pp=_delta_pp(markup, markup_prev),
                series=k.series_markup,
            )
            if can_see_margin
            else KpiMarkup()
        ),
        rows_with_sales=KpiShare(value=k.with_sales, of_total=k.rows),
        ageing=KpiAgeing(
            avg_days=round(k.ageing_avg, 1) if k.ageing_avg is not None else None,
            up_to_30=k.up_to_30,
            from_31_to_60=k.from_31_to_60,
            over_60=k.over_60,
        ),
    )


def _per_operation(value: Any, operations: int) -> Optional[float]:
    return float(value) / operations if operations else None


def _round2(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 2)


def _operations_kpis(k: board.Kpis) -> Dict[str, Any]:
    """Operaciones, Ticket promedio (Facturado / Operaciones) and Unids/Venta (Unidades / Operaciones). They need
    no profit permission: they read the same figures as Facturado and Unidades."""
    ticket, ticket_prev = _per_operation(k.gross, k.operations), _per_operation(k.prev_gross, k.prev_operations)
    per_sale, per_sale_prev = _per_operation(k.units, k.operations), _per_operation(k.prev_units, k.prev_operations)
    return {
        "operations": KpiUnits(
            value=k.operations,
            delta_pct=delta_pct(k.operations, k.prev_operations),
            series=k.series_operations,
        ),
        "ticket": KpiTicket(
            value=_round2(ticket),
            delta_pct=delta_pct(ticket, ticket_prev) if ticket is not None else None,
            series=[_round2(_per_operation(g, n)) for g, n in zip(k.series_gross, k.series_operations)],
        ),
        "units_per_sale": KpiRatio(
            value=_round2(per_sale),
            delta_pct=delta_pct(per_sale, per_sale_prev) if per_sale is not None else None,
        ),
    }


class KpiSinIva(BaseModel):
    """canal=fuera (metricas-fuera-iva): the Venta-based figures WITHOUT VAT, what the screen shows by default --
    Facturado (`gross`, with its delta and daily series), Ticket promedio (`ticket`, Facturado / operations) and the
    "sin producto" lines' amount. They need no profit permission, like their con IVA counterparts."""

    gross: KpiMoney
    ticket: KpiTicket
    sin_producto_monto: float


def build_sin_iva_kpis(k: board.Kpis, sin_producto_monto: Any) -> KpiSinIva:
    """`kpis.sin_iva` from a canal=fuera board (`Board.net`): the same formulas as `gross` and `ticket` over the
    Venta without VAT."""
    series = k.series_gross_net or []
    ticket, ticket_prev = _per_operation(k.gross_net, k.operations), _per_operation(k.prev_gross_net, k.prev_operations)
    return KpiSinIva(
        gross=KpiMoney(
            value=round_money(k.gross_net),
            delta_pct=delta_pct(k.gross_net, k.prev_gross_net),
            series=[round_money(v) for v in series],
        ),
        ticket=KpiTicket(
            value=_round2(ticket),
            delta_pct=delta_pct(ticket, ticket_prev) if ticket is not None else None,
            series=[_round2(_per_operation(g, n)) for g, n in zip(series, k.series_operations)],
        ),
        sin_producto_monto=round_money(sin_producto_monto),
    )


def build_board_kpis(k: board.Kpis, can_see_margin: bool) -> BoardKpisWithAds:
    """`build_kpis` plus the ads block and Total TP: each present only with its toggle ON and the profit-view
    permission; and the operations figures, always."""
    ads = _kpi_ads(k.ads, k.gross) if can_see_margin and k.ads is not None else None
    tp = (
        KpiTp(
            value=round_money(k.total_tp),
            incompletos=k.tp_incompletos,
            con_cupones=round_money(k.total_tp + k.tp_cupon_aportes)
            if k.total_tp is not None and k.tp_cupon_aportes
            else None,
        )
        if can_see_margin and k.tp_incompletos is not None
        else None
    )
    sell = sell_in_out_of(k) if can_see_margin else None
    cupones = kpi_cupones_of(k) if can_see_margin else None
    return BoardKpisWithAds(
        **build_kpis(k, can_see_margin).model_dump(),
        ads=ads,
        total_tp=tp,
        sell_in_out=sell,
        cupones=cupones,
        **_operations_kpis(k),
    )
