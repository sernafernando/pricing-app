"""Which seller coupon campaign a coupon line belongs to (ml-coupon-campaigns S8, the owner's rule). The ONE place
that decides it: the Cupones tab, its manual picks and the metrics all read this.

ML never links a sale to its `C-MLA…` campaign (`/orders/{id}/discounts` carries a per-sale coupon id), so:
- only seller-funded lines (`amount_seller > 0`: the report gives each line its share of the payment's `coupon_fee`
  charge) are attributed: ML-funded coupons are not ours;
- a campaign is a candidate when it was live at the sale (`start <= sold_at <= finish`, an open bound counts as live),
  belongs to the order's store (a campaign or an order with no known store matches any), the order's cart reaches its
  minimum purchase (`min_purchase_amount`, as ML applies it), the cart's coupon is not above its cap
  (`max_discount`: ML never charges more; the cart is every order of the pack), and either its percentage matches the
  line (`amount_total / base` between `SHARE_FLOOR` of it and `TOLERANCE_PP` points above) or the cart's whole coupon
  is exactly its cap and its percentage of the cart reaches that cap;
- one candidate: automatic (`auto`); none: "Sin asignar" (`none`); more than one, until someone picks another:
  - when ML counted the uses of any candidate (`used_coupons`, cupones-igualar-ml S1: same-start campaigns with the same
    cap matched alike, and the age rule gave NEW FOLL's capped sales to Recompra, which ML says was used once), ML's
    count decides (`ml_used`): first a candidate with room left (its count, which is of distinct buyers, minus the other
    buyers already in it: those of automatic sales and of picks live at the sale first, then these, by sale time), then one ML never read (a seed), then the largest count; a
    candidate ML says was never used comes last; the oldest breaks a tie inside each of those tiers; the other lines
    of a sale already in one of the candidates stay with it (one coupon per sale);
  - otherwise the oldest of them takes it (`oldest`, owner 21/12: the earliest start, an open start first, the lowest
    id on a tie);
- a manual pick (the newest one of the line, else of its order: one coupon per sale) wins (`manual`); a pick of no
  campaign puts the line back to `none`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import AbstractSet, Iterable, Mapping, Optional

AUTO = "auto"
MANUAL = "manual"
OLDEST = "oldest"
ML_USED = "ml_used"
NONE = "none"
TOLERANCE_PP = Decimal("0.1")
# A coupon is never above its percentage but can be somewhat under it: ML applies it to a smaller base than the sale's
# price (prod, October 2026: Gauss's 5 % coupons are 4,6-4,9 % of the price, about 5 % / 1,04).
SHARE_FLOOR = Decimal("0.9")

LineKey = tuple[int, int, int]  # (order_id, detail_index, item_index)


@dataclass(frozen=True)
class CampaignRule:
    campaign_id: int
    start: Optional[datetime]
    finish: Optional[datetime]
    percentage: Optional[Decimal]
    max_discount: Optional[Decimal]
    min_purchase: Optional[Decimal] = None
    tienda: Optional[str] = None  # the store the campaign runs in (`ml_tiendas_oficiales.nombre`); None: unknown
    used_coupons: Optional[int] = (
        None  # ML's count of the buyers who used the campaign's coupon; None: ML never read it (a seed)
    )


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
    cart: Optional[Decimal] = None  # the order's items total: what ML checks the minimum purchase against
    tienda: Optional[str] = None  # the order's store (`ml_tiendas_oficiales.nombre`); None: unknown
    # ML caps the coupon of the whole cart (gbs, PR 2832: two orders of one pack sum the $30.000 cap):
    pack_coupon: Optional[Decimal] = None  # the seller-funded coupon of the cart's orders; None: the line's own
    pack_total: Optional[Decimal] = None  # the items total of those orders; None: `cart`
    buyer_id: Optional[int] = None  # ML's `used_coupons` counts buyers; None: unknown, the order counts as one

    @property
    def key(self) -> LineKey:
        return (self.order_id, self.detail_index, self.item_index)

    @property
    def buyer(self) -> tuple[str, int]:
        return ("order", self.order_id) if self.buyer_id is None else ("buyer", self.buyer_id)


@dataclass(frozen=True)
class Attribution:
    how: str
    campaign_id: Optional[int]
    candidates: tuple[int, ...]


def _live(rule: CampaignRule, when: datetime) -> bool:
    return (rule.start is None or rule.start <= when) and (rule.finish is None or when <= rule.finish)


def _matches(rule: CampaignRule, line: CouponLine) -> bool:
    if rule.tienda is not None and line.tienda is not None and rule.tienda != line.tienda:
        return False
    if rule.min_purchase is not None and line.cart is not None and line.cart < rule.min_purchase:
        return False
    coupon = line.pack_coupon if line.pack_coupon is not None else line.amount_total
    whole = next((total for total in (line.pack_total, line.cart, line.base) if total is not None), None)
    if rule.max_discount is not None and coupon > rule.max_discount:
        # ML never charges a coupon above its cap (gbs 22/12: $30.000 coupons went to FOLL, capped at $24.000).
        return False
    if rule.max_discount is not None and coupon == rule.max_discount:
        # The cap, but only of a campaign whose percentage of the cart reaches it.
        if rule.percentage is None or not whole or whole * rule.percentage / 100 >= rule.max_discount:
            return True
    if rule.percentage is None or not line.base:
        return False
    share = line.amount_total * 100 / line.base
    return rule.percentage * SHARE_FLOOR - TOLERANCE_PP <= share <= rule.percentage + TOLERANCE_PP


def candidates(line: CouponLine, campaigns: Iterable[CampaignRule]) -> tuple[int, ...]:
    """The campaigns live at the sale, of the order's store and reached by its cart, whose percentage or cap matches the
    line, by campaign id."""
    return tuple(sorted(r.campaign_id for r in campaigns if _live(r, line.sold_at) and _matches(r, line)))


def _started(number: int, by_id: Mapping[int, CampaignRule]) -> tuple[bool, datetime, int]:
    start = by_id[number].start
    return (start is not None, start or datetime.min, number)


def _oldest(found: tuple[int, ...], by_id: Mapping[int, CampaignRule]) -> int:
    """The candidate that started first: an open start is the oldest, a tie goes to the lowest id."""
    return min(found, key=lambda number: _started(number, by_id))


def _by_ml_use(found: tuple[int, ...], by_id: Mapping[int, CampaignRule], taken: Mapping[int, int]) -> int:
    """The candidate ML's counts point to: room left, then never read by ML, then the largest count, never-used last;
    the oldest inside a tier. `taken`: the other buyers each campaign already has."""

    def rank(number: int) -> tuple[int, int, tuple[bool, datetime, int]]:
        used = by_id[number].used_coupons
        if used is None:
            tier = 1
        elif used - taken.get(number, 0) > 0:
            tier = 0
        elif used > 0:
            tier = 2
        else:
            tier = 3
        return (tier, -(used or 0) if tier == 2 else 0, _started(number, by_id))

    return min(found, key=rank)


def attribute(
    lines: Iterable[CouponLine],
    campaigns: Iterable[CampaignRule],
    picks: Mapping[LineKey, Optional[int]],
    refunded: AbstractSet[int] = frozenset(),
) -> dict[LineKey, Attribution]:
    """Each seller-funded line's attribution; ML-funded lines are left out. `refunded`: the fully refunded or cancelled
    orders, which get a campaign but take none of ML's room, as ML's figures leave them out."""
    rules = list(campaigns)
    by_id = {r.campaign_id: r for r in rules}
    # One coupon per sale: a line with no pick of its own takes the newest pick of its order (a line built from the
    # payment's `coupon_fee` alone gets another key once ML gives the order's discounts). `picks` is ordered oldest to
    # newest (`report.current_picks`), so the last one of each order wins.
    by_order: dict[int, Optional[int]] = {key[0]: picked for key, picked in picks.items()}
    out: dict[LineKey, Attribution] = {}
    tied: list[tuple[CouponLine, tuple[int, ...]]] = []
    # The orders each campaign has (one coupon per sale) and the buyers that fill ML's room: automatic and picked ones
    # first.
    orders_in: dict[int, set[int]] = {}
    buyers_in: dict[int, set[tuple[str, int]]] = {}

    def put(line: CouponLine, number: int) -> None:
        orders_in.setdefault(number, set()).add(line.order_id)
        # A pick into a campaign not live at the sale (or no longer stored) is not one of ML's uses; counting it would
        # also make the result depend on whether the range reads that sale.
        if line.order_id not in refunded and number in by_id and _live(by_id[number], line.sold_at):
            buyers_in.setdefault(number, set()).add(line.buyer)

    for line in lines:
        if not line.amount_seller or line.amount_seller <= 0:
            continue
        found = candidates(line, rules)
        if line.key in picks or line.order_id in by_order:
            picked = picks[line.key] if line.key in picks else by_order[line.order_id]
            out[line.key] = Attribution(MANUAL if picked is not None else NONE, picked, found)
        elif len(found) == 1:
            out[line.key] = Attribution(AUTO, found[0], found)
        elif found:
            tied.append((line, found))
            continue
        else:
            out[line.key] = Attribution(NONE, None, found)
        if out[line.key].campaign_id is not None:
            put(line, out[line.key].campaign_id)
    for line, found in sorted(tied, key=lambda pair: (pair[0].sold_at, pair[0].key)):
        if all(by_id[number].used_coupons is None for number in found):
            out[line.key] = Attribution(OLDEST, _oldest(found, by_id), found)
            continue
        # One coupon per sale: a line whose order already sits in one of its candidates stays with it.
        already = [number for number in found if line.order_id in orders_in.get(number, ())]
        if already:
            chosen = _oldest(tuple(already), by_id)
        else:
            taken = {number: len(buyers_in.get(number, set()) - {line.buyer}) for number in found}
            chosen = _by_ml_use(found, by_id, taken)
        out[line.key] = Attribution(ML_USED, chosen, found)
        put(line, chosen)
    return out
