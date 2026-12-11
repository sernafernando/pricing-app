"""The Cupones tab's per-campaign cross-check (ml-coupon-campaigns S1, S8). Read-only.

Lists the stored seller coupon campaigns live at some point of `[desde, hasta]` (Buenos Aires days). For each:
- "Según ML": `used_coupons` and `budget - remaining_budget` as the worker last stored them (`synced_at`);
- "Según nuestras ventas": the seller-funded coupon lines attributed to it (`attribution.attribute`) over the
  campaign's whole life, so both sides cover the same window: distinct orders and the sum of `amount_seller`;
- "Diferencia": ours minus ML's (orders minus used coupons, amount minus consumed).

A line's sale moment is its order's `date_created` (when the coupon was used). The lines of `[desde, hasta]` that wait
for a pick (`ambiguous`) or have no campaign (`none`) are listed apart with their candidates, for the manual pick.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.services.ml_coupon_campaigns.attribution import (
    AMBIGUOUS,
    NONE,
    Attribution,
    CampaignRule,
    CouponLine,
    LineKey,
    attribute,
)

BUSINESS_TZ = ZoneInfo(BUSINESS_TIMEZONE)


@dataclass(frozen=True)
class CampaignRow:
    campaign_id: int
    ml_id: str
    name: str
    status: Optional[str]
    start_date: Optional[datetime]
    finish_date: Optional[datetime]
    percentage: Optional[Decimal]
    max_discount: Optional[Decimal]
    synced_at: datetime
    ml_used_coupons: Optional[int]
    ml_consumed: Optional[Decimal]
    our_orders: int
    our_amount: Decimal
    diff_orders: Optional[int]
    diff_amount: Optional[Decimal]


@dataclass(frozen=True)
class PendingLine:
    order_id: int
    detail_index: int
    item_index: int
    item_id: Optional[str]
    sold_at: datetime
    amount_seller: Decimal
    how: str
    candidates: tuple[int, ...]


@dataclass
class CampaignsReport:
    desde: date
    hasta: date
    synced_at: Optional[datetime]
    campaigns: list[CampaignRow] = field(default_factory=list)
    pending: list[PendingLine] = field(default_factory=list)
    por_elegir_orders: int = 0
    sin_asignar_orders: int = 0


def _utc(when: Optional[datetime]) -> Optional[datetime]:
    if when is None:
        return None
    return when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)


def _bounds(desde: date, hasta: date) -> tuple[datetime, datetime]:
    start = datetime.combine(desde, time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    end = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    return start, end


def _rule(c: MlCouponCampaign) -> CampaignRule:
    return CampaignRule(
        campaign_id=int(c.campaign_id),
        start=_utc(c.start_date),
        finish=_utc(c.finish_date),
        percentage=c.percentage,
        max_discount=c.max_discount,
    )


def _window(shown: list[CampaignRule], start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """The span the lines are read from: the range plus every shown campaign's life. A campaign with an open end does
    not widen the span on that side (it would read the whole coupon history)."""
    lo, hi = start, end
    for r in shown:
        if r.start is not None:
            lo = min(lo, r.start)
        if r.finish is not None:
            hi = max(hi, r.finish + timedelta(seconds=1))
    return lo, hi


def _lines(
    db: Session, lo: Optional[datetime], hi: Optional[datetime], order_ids: Optional[set[int]] = None
) -> list[CouponLine]:
    q = (
        db.query(MlOrderDiscountLine, MlOrdersOps.date_created, MlOrdersOps.total_amount)
        .join(MlOrdersOps, MlOrdersOps.order_id == MlOrderDiscountLine.order_id)
        .filter(
            MlOrderDiscountLine.type == "coupon",
            MlOrderDiscountLine.amount_seller > 0,
            MlOrdersOps.date_created.isnot(None),
        )
    )
    if lo is not None:
        q = q.filter(MlOrdersOps.date_created >= lo)
    if hi is not None:
        q = q.filter(MlOrdersOps.date_created < hi)
    if order_ids is not None:
        q = q.filter(MlOrderDiscountLine.order_id.in_(order_ids))
    rows = q.all()
    order_ids = {int(line.order_id) for line, _, _ in rows}
    bases: dict[tuple[int, str], Decimal] = {}
    if order_ids:
        for item in db.query(MlOrderItemOps).filter(MlOrderItemOps.order_id.in_(order_ids)):
            if item.unit_price is not None:
                key = (int(item.order_id), str(item.item_id))
                bases[key] = bases.get(key, Decimal("0")) + item.unit_price * (item.quantity or 1)
    out: list[CouponLine] = []
    for line, created, total in rows:
        base = bases.get((int(line.order_id), str(line.item_id)), total)
        out.append(
            CouponLine(
                order_id=int(line.order_id),
                detail_index=int(line.detail_index),
                item_index=int(line.item_index),
                sold_at=_utc(created),
                amount_seller=line.amount_seller or Decimal("0"),
                amount_total=line.amount_total or Decimal("0"),
                base=base,
                item_id=line.item_id,
            )
        )
    return out


def current_picks(db: Session, order_ids: set[int]) -> dict[LineKey, Optional[int]]:
    """The newest manual pick of each line of these orders."""
    picks: dict[LineKey, Optional[int]] = {}
    if not order_ids:
        return picks
    rows = (
        db.query(MlCouponAssignment).filter(MlCouponAssignment.order_id.in_(order_ids)).order_by(MlCouponAssignment.id)
    )
    for a in rows:
        picks[(int(a.order_id), int(a.detail_index), int(a.item_index))] = (
            int(a.campaign_id) if a.campaign_id is not None else None
        )
    return picks


def _consumed(c: MlCouponCampaign) -> Optional[Decimal]:
    if c.budget is None or c.remaining_budget is None:
        return None
    return Decimal(c.budget) - Decimal(c.remaining_budget)


def campaigns_report(db: Session, desde: date, hasta: date) -> CampaignsReport:
    start, end = _bounds(desde, hasta)
    stored = db.query(MlCouponCampaign).all()
    rules = {int(c.campaign_id): _rule(c) for c in stored}
    shown = [
        c
        for c in stored
        if (rules[int(c.campaign_id)].start is None or rules[int(c.campaign_id)].start < end)
        and (rules[int(c.campaign_id)].finish is None or rules[int(c.campaign_id)].finish >= start)
    ]
    shown.sort(key=lambda c: (-(_utc(c.start_date) or start).timestamp(), c.name))
    synced = [_utc(c.synced_at) for c in stored]
    got = CampaignsReport(desde=desde, hasta=hasta, synced_at=max(synced) if synced else None)

    lo, hi = _window([rules[int(c.campaign_id)] for c in shown], start, end)
    lines = _lines(db, lo, hi)
    by_key = {line.key: line for line in lines}
    attributed = attribute(lines, rules.values(), current_picks(db, {line.order_id for line in lines}))

    orders: dict[int, set[int]] = {}
    amounts: dict[int, Decimal] = {}
    por_elegir: set[int] = set()
    sin_asignar: set[int] = set()
    for key, a in attributed.items():
        line = by_key[key]
        if a.campaign_id is not None:
            orders.setdefault(a.campaign_id, set()).add(line.order_id)
            amounts[a.campaign_id] = amounts.get(a.campaign_id, Decimal("0")) + line.amount_seller
            continue
        if not (start <= line.sold_at < end):
            continue
        (por_elegir if a.how == AMBIGUOUS else sin_asignar).add(line.order_id)
        got.pending.append(
            PendingLine(
                order_id=line.order_id,
                detail_index=line.detail_index,
                item_index=line.item_index,
                item_id=line.item_id,
                sold_at=line.sold_at,
                amount_seller=line.amount_seller,
                how=AMBIGUOUS if a.how == AMBIGUOUS else NONE,
                candidates=a.candidates,
            )
        )
    got.pending.sort(key=lambda p: (p.sold_at, p.order_id, p.detail_index, p.item_index))
    got.por_elegir_orders = len(por_elegir)
    got.sin_asignar_orders = len(sin_asignar)

    for c in shown:
        number = int(c.campaign_id)
        consumed = _consumed(c)
        ours = len(orders.get(number, set()))
        amount = amounts.get(number, Decimal("0"))
        got.campaigns.append(
            CampaignRow(
                campaign_id=number,
                ml_id=c.ml_id,
                name=c.name,
                status=c.status,
                start_date=_utc(c.start_date),
                finish_date=_utc(c.finish_date),
                percentage=c.percentage,
                max_discount=c.max_discount,
                synced_at=_utc(c.synced_at),
                ml_used_coupons=c.used_coupons,
                ml_consumed=consumed,
                our_orders=ours,
                our_amount=amount,
                diff_orders=None if c.used_coupons is None else ours - int(c.used_coupons),
                diff_amount=None if consumed is None else amount - consumed,
            )
        )
    return got


class LineNotFound(LookupError):
    """No seller-funded coupon line with that key (an ML-funded line is not ours to pick)."""


class PickRefused(ValueError):
    """The campaign is not one the line may take."""


def pick(db: Session, key: LineKey, campaign_id: Optional[int], user_id: int) -> Attribution:
    """Records a manual pick of a line's campaign (owner S8): a line waiting for a pick takes one of its candidates; a
    line with no candidate takes any stored campaign; `None` puts it back to "Sin asignar". One new row per pick."""
    order_id = key[0]
    rules = [_rule(c) for c in db.query(MlCouponCampaign).all()]
    line = next((x for x in _lines(db, None, None, {order_id}) if x.key == key), None)
    if line is None:
        raise LineNotFound(key)
    current = attribute([line], rules, {})[key]
    if campaign_id is not None:
        allowed = current.candidates or tuple(r.campaign_id for r in rules)
        if campaign_id not in allowed:
            raise PickRefused(campaign_id)
    db.add(
        MlCouponAssignment(
            order_id=key[0], detail_index=key[1], item_index=key[2], campaign_id=campaign_id, assigned_by_id=user_id
        )
    )
    db.commit()
    return attribute([line], rules, {key: campaign_id})[key]
