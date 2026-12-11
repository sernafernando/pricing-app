"""ml-coupon-campaigns S8 (owner's rule): which seller coupon campaign a coupon line belongs to. ML never says it, so a
seller-funded line goes to the campaign live at the sale whose percentage or cap matches: exactly one match is
automatic, more than one waits for a manual pick among them, none is "Sin asignar". ML-funded lines are not ours."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.services.ml_coupon_campaigns.attribution import (
    AMBIGUOUS,
    AUTO,
    MANUAL,
    NONE,
    CampaignRule,
    CouponLine,
    attribute,
)

DEC = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
JAN = datetime(2027, 1, 1, 2, 59, 59, tzinfo=timezone.utc)
SOLD = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)

NEW_FOLL = CampaignRule(
    campaign_id=1996251, start=DEC, finish=JAN, percentage=Decimal("15"), max_discount=Decimal("30000")
)
FOLL = CampaignRule(campaign_id=1996291, start=DEC, finish=JAN, percentage=Decimal("12"), max_discount=Decimal("24000"))
RECOMPRA = CampaignRule(
    campaign_id=1996224, start=DEC, finish=JAN, percentage=Decimal("10"), max_discount=Decimal("30000")
)
CAMPAIGNS = [NEW_FOLL, FOLL, RECOMPRA]


def line(order_id: int, amount: str, base: str, *, seller: bool = True, sold_at: datetime = SOLD) -> CouponLine:
    return CouponLine(
        order_id=order_id,
        detail_index=0,
        item_index=0,
        sold_at=sold_at,
        amount_seller=Decimal(amount) if seller else Decimal("0"),
        amount_total=Decimal(amount),
        base=Decimal(base),
    )


def test_exactly_one_matching_campaign_is_automatic() -> None:
    got = attribute([line(1, "15000", "100000")], CAMPAIGNS, picks={})
    assert got[(1, 0, 0)].how == AUTO
    assert got[(1, 0, 0)].campaign_id == NEW_FOLL.campaign_id
    assert got[(1, 0, 0)].candidates == (NEW_FOLL.campaign_id,)


def test_more_than_one_match_waits_for_a_pick_among_them() -> None:
    """A capped coupon of $30.000 matches NEW FOLL's cap and Recompra's cap."""
    got = attribute([line(2, "30000", "400000")], CAMPAIGNS, picks={})[(2, 0, 0)]
    assert (got.how, got.campaign_id) == (AMBIGUOUS, None)
    assert got.candidates == (RECOMPRA.campaign_id, NEW_FOLL.campaign_id)


def test_no_match_is_sin_asignar() -> None:
    got = attribute([line(3, "7000", "100000")], CAMPAIGNS, picks={})[(3, 0, 0)]
    assert (got.how, got.campaign_id, got.candidates) == (NONE, None, ())


def test_a_campaign_not_live_at_the_sale_is_not_a_candidate() -> None:
    november = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
    got = attribute([line(4, "15000", "100000", sold_at=november)], CAMPAIGNS, picks={})[(4, 0, 0)]
    assert got.how == NONE


def test_the_percentage_matches_within_a_tenth_of_a_point() -> None:
    assert attribute([line(5, "12090", "100000")], CAMPAIGNS, picks={})[(5, 0, 0)].campaign_id == FOLL.campaign_id
    assert attribute([line(6, "12200", "100000")], CAMPAIGNS, picks={})[(6, 0, 0)].how == NONE


def test_ml_funded_lines_are_not_attributed() -> None:
    assert attribute([line(7, "15000", "100000", seller=False)], CAMPAIGNS, picks={}) == {}


def test_a_manual_pick_wins_and_a_null_pick_puts_it_back_to_sin_asignar() -> None:
    lines = [line(2, "30000", "400000"), line(3, "7000", "100000")]
    got = attribute(lines, CAMPAIGNS, picks={(2, 0, 0): RECOMPRA.campaign_id, (3, 0, 0): None})
    assert (got[(2, 0, 0)].how, got[(2, 0, 0)].campaign_id) == (MANUAL, RECOMPRA.campaign_id)
    assert got[(2, 0, 0)].candidates == (RECOMPRA.campaign_id, NEW_FOLL.campaign_id)
    assert (got[(3, 0, 0)].how, got[(3, 0, 0)].campaign_id) == (NONE, None)
