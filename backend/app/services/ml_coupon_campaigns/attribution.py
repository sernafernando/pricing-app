"""Which seller coupon campaign a coupon line belongs to (ml-coupon-campaigns S8, the owner's rule). The ONE place
that decides it: the Cupones tab, its manual picks and the metrics all read this.

ML never links a sale to its `C-MLA…` campaign (`/orders/{id}/discounts` carries a per-sale coupon id), so:
- only seller-funded lines (`amount_seller > 0`) are attributed: ML-funded coupons are not ours;
- a campaign is a candidate when it was live at the sale (`start <= sold_at <= finish`, an open bound counts as live)
  and either its percentage matches the line (within `TOLERANCE_PP` points of `amount_total / base`) or the line is
  exactly its cap (`max_discount`);
- one candidate: automatic (`auto`); more than one: waits for a manual pick among them (`ambiguous`); none: "Sin
  asignar" (`none`);
- a manual pick (the newest one of the line) wins (`manual`); a pick of no campaign puts the line back to `none`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Iterable, Mapping, Optional

AUTO = "auto"
MANUAL = "manual"
AMBIGUOUS = "ambiguous"
NONE = "none"
TOLERANCE_PP = Decimal("0.1")

LineKey = tuple[int, int, int]  # (order_id, detail_index, item_index)


@dataclass(frozen=True)
class CampaignRule:
    campaign_id: int
    start: Optional[datetime]
    finish: Optional[datetime]
    percentage: Optional[Decimal]
    max_discount: Optional[Decimal]


@dataclass(frozen=True)
class CouponLine:
    order_id: int
    detail_index: int
    item_index: int
    sold_at: datetime
    amount_seller: Decimal
    amount_total: Decimal
    base: Optional[Decimal]  # what the percentage applies to: the item's price × quantity (or the order's total)
    item_id: Optional[str] = None

    @property
    def key(self) -> LineKey:
        return (self.order_id, self.detail_index, self.item_index)


@dataclass(frozen=True)
class Attribution:
    how: str
    campaign_id: Optional[int]
    candidates: tuple[int, ...]


def _live(rule: CampaignRule, when: datetime) -> bool:
    return (rule.start is None or rule.start <= when) and (rule.finish is None or when <= rule.finish)


def _matches(rule: CampaignRule, line: CouponLine) -> bool:
    if rule.max_discount is not None and line.amount_total == rule.max_discount:
        return True
    if rule.percentage is None or not line.base:
        return False
    share = line.amount_total * 100 / line.base
    return abs(share - rule.percentage) <= TOLERANCE_PP


def candidates(line: CouponLine, campaigns: Iterable[CampaignRule]) -> tuple[int, ...]:
    """The campaigns live at the sale whose percentage or cap matches the line, by campaign id."""
    return tuple(sorted(r.campaign_id for r in campaigns if _live(r, line.sold_at) and _matches(r, line)))


def attribute(
    lines: Iterable[CouponLine],
    campaigns: Iterable[CampaignRule],
    picks: Mapping[LineKey, Optional[int]],
) -> dict[LineKey, Attribution]:
    """Each seller-funded line's attribution; ML-funded lines are left out."""
    rules = list(campaigns)
    out: dict[LineKey, Attribution] = {}
    for line in lines:
        if not line.amount_seller or line.amount_seller <= 0:
            continue
        found = candidates(line, rules)
        if line.key in picks:
            picked = picks[line.key]
            out[line.key] = Attribution(MANUAL if picked is not None else NONE, picked, found)
        elif len(found) == 1:
            out[line.key] = Attribution(AUTO, found[0], found)
        elif found:
            out[line.key] = Attribution(AMBIGUOUS, None, found)
        else:
            out[line.key] = Attribution(NONE, None, found)
    return out
