"""Coupon-campaign aportes per sold line (ml-coupon-campaigns S4, S5b): what Métricas ML adds to Total Gauss for
"Ganancia con cupones".

Each coupon campaign live in `[desde, hasta]` gets its aportes over that range cut to its life
(`contributions.coupon_aportes`, the Product Ads rule, as `report.campaigns_report` counts them), and they are spread
onto the campaign's attributed seller-funded coupon lines sold in the range, proportionally to each line's net coupon
(`report._net`). The lines and the sales rule are the Cupones report's (`report._lines`: relevant payment statuses,
dated by the newest approval, full refunds out, a partial refund nets the coupon); the attribution is the one rule
(`attribution.attribute`, with the current manual picks). Lines waiting for a pick, "Sin asignar" lines, ML-funded
coupons and fully refunded sales take nothing.

Aportes are income: the board ADDS them to Total Gauss (never subtracts them).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.ml_ads import MlAdsCampaignContribution
from app.models.ml_coupon_campaign import MlCouponCampaign
from app.services.ml_ads.contributions import COUPON, CONTRIBUTION_LIVE, coupon_aportes
from app.services.ml_coupon_campaigns.attribution import attribute
from app.services.ml_coupon_campaigns.report import _bounds, _life, _lines, _net, _rule, current_picks

LineAportes = dict[tuple[int, str], Decimal]
LINE_PRECISION = Decimal("0.000001")  # the board reads each line's aporte with 6 decimals


def line_aportes(db: Session, desde: date, hasta: date) -> LineAportes:
    """The coupon aportes of each sold line of `[desde, hasta]` (Buenos Aires days), keyed by `(order_id, item_id)`.
    Lines that take nothing are absent. Every read runs in a savepoint (a fixed three statements when no live coupon
    contribution touches the range): a failure rolls back to it and raises, and the caller's transaction stays
    usable."""
    C = MlAdsCampaignContribution
    with db.begin_nested():
        numbers = {
            int(n)
            for (n,) in db.query(C.campaign_id)
            .filter(C.channel == COUPON, CONTRIBUTION_LIVE, C.date_from <= hasta, C.date_to >= desde)
            .distinct()
        }
        return _spread(db, desde, hasta, numbers) if numbers else {}


def _spread(db: Session, desde: date, hasta: date, numbers: set[int]) -> LineAportes:
    campaigns = db.query(MlCouponCampaign).all()
    windows: dict[int, tuple[date, date]] = {}
    for c in campaigns:
        number = int(c.campaign_id)
        if number not in numbers:
            continue
        first, last = _life(c)
        start, end = max(first, desde), min(last, hasta)
        if start <= end:
            windows[number] = (start, end)
    aportes = {number: value for number, value in coupon_aportes(db, windows).items() if value}
    if not aportes:
        return {}

    lo, hi = _bounds(desde, hasta)
    lines, sales = _lines(db, lo, hi)
    by_key = {line.key: line for line in lines}
    rules = [_rule(c) for c in campaigns]
    nets: dict[int, list[tuple[tuple[int, str], Decimal]]] = {}
    for key, a in attribute(lines, rules, current_picks(db, {line.order_id for line in lines})).items():
        if a.campaign_id not in aportes:
            continue
        line = by_key[key]
        sale = sales[line.order_id]
        if sale.refunded or line.item_id is None:
            continue
        net = _net(line, sale)
        if net > 0:
            nets.setdefault(a.campaign_id, []).append(((line.order_id, str(line.item_id)), net))

    out: LineAportes = {}
    for number, shares in nets.items():
        # Cut to the board's 6 decimals; the last line takes the remainder, so the lines sum exactly to the aporte.
        total = sum((net for _, net in shares), Decimal("0"))
        given = Decimal("0")
        for index, (key, net) in enumerate(shares):
            if index == len(shares) - 1:
                share = aportes[number] - given
            else:
                share = (aportes[number] * net / total).quantize(LINE_PRECISION)
                given += share
            out[key] = out.get(key, Decimal("0")) + share
    return out
