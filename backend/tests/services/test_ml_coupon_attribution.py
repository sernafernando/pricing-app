"""ml-coupon-campaigns S8 (owner's rule): which seller coupon campaign a coupon line belongs to. ML never says it, so a
seller-funded line goes to the campaign live at the sale whose percentage or cap matches: exactly one match is
automatic, more than one goes to the oldest of them (owner 21/12) until someone picks another, none is "Sin asignar".
ML-funded lines are not ours."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

from app.services.ml_coupon_campaigns.attribution import (
    AUTO,
    MANUAL,
    ML_USED,
    NONE,
    OLDEST,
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


def test_more_than_one_match_goes_to_the_oldest_campaign() -> None:
    """A capped coupon of $30.000 matches NEW FOLL's cap and Recompra's cap. Recompra started a day earlier, so it is the
    oldest and takes the line even though its id is the higher one; the candidates stay, for a pick to override it."""
    earlier = DEC.replace(day=2)
    old_recompra = CampaignRule(1996299, earlier, JAN, Decimal("10"), Decimal("30000"))
    got = attribute([line(2, "30000", "400000")], [NEW_FOLL, FOLL, old_recompra], picks={})[(2, 0, 0)]
    assert (got.how, got.campaign_id) == (OLDEST, old_recompra.campaign_id)
    assert got.candidates == (NEW_FOLL.campaign_id, old_recompra.campaign_id)


def test_campaigns_that_started_together_go_to_the_lowest_id_and_an_open_start_is_the_oldest() -> None:
    together = attribute([line(2, "30000", "400000")], CAMPAIGNS, picks={})[(2, 0, 0)]
    assert (together.how, together.campaign_id) == (OLDEST, RECOMPRA.campaign_id)

    open_start = CampaignRule(1996300, None, JAN, Decimal("15"), Decimal("30000"))
    got = attribute([line(2, "30000", "400000")], [*CAMPAIGNS, open_start], picks={})[(2, 0, 0)]
    assert (got.how, got.campaign_id) == (OLDEST, open_start.campaign_id)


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


# cupones-igualar-ml S1 (gbs comparison 22/12): ML's own count of used coupons breaks a tie before age.
def _with_used(rule: CampaignRule, used) -> CampaignRule:
    return CampaignRule(
        rule.campaign_id,
        rule.start,
        rule.finish,
        rule.percentage,
        rule.max_discount,
        rule.min_purchase,
        rule.tienda,
        used_coupons=used,
    )


def test_a_capped_coupon_goes_to_the_campaign_ml_says_was_used_not_to_the_oldest() -> None:
    """Dec, real case: Recompra (10 %, cap 30.000) and NEW FOLL (15 %, cap 30.000) start together, so a capped
    $30.000 coupon matches both and the old rule gave it to Recompra (lowest id). ML says Recompra was used once (by a
    10 % sale of its own) and NEW FOLL 209 times: the capped sales are NEW FOLL's."""
    recompra = _with_used(RECOMPRA, 1)
    new_foll = _with_used(NEW_FOLL, 209)
    lines = [line(1, "3376.8", "33768")] + [line(n, "30000", "400000") for n in range(2, 13)]
    got = attribute(lines, [new_foll, recompra], picks={})
    assert (got[(1, 0, 0)].how, got[(1, 0, 0)].campaign_id) == ("auto", RECOMPRA.campaign_id)
    for n in range(2, 13):
        assert (got[(n, 0, 0)].how, got[(n, 0, 0)].campaign_id) == (ML_USED, NEW_FOLL.campaign_id)
        assert got[(n, 0, 0)].candidates == (RECOMPRA.campaign_id, NEW_FOLL.campaign_id)


def test_a_campaign_ml_says_was_never_used_takes_no_tied_sale() -> None:
    """Dec, real case: Carritos and FOLL are both 12 % with a 24.000 cap; ML says Carritos was used 0 times and FOLL
    12. A capped sale over Carritos' minimum goes to FOLL even though Carritos has the lower id."""
    carritos = CampaignRule(1996242, DEC, JAN, Decimal("12"), Decimal("24000"), Decimal("164889"), used_coupons=0)
    foll = _with_used(FOLL, 12)
    got = attribute([line(20, "24000", "300000")], [carritos, foll], picks={})[(20, 0, 0)]
    assert (got.how, got.campaign_id) == (ML_USED, FOLL.campaign_id)


def test_room_is_filled_in_sale_order_and_then_the_largest_ml_count_takes_the_rest() -> None:
    """ML says Recompra and NEW FOLL were each used once. Three capped sales with no sale of their own fill them
    by sale time: the first fills Recompra's room, the second NEW FOLL's, and with both full the third goes to
    the largest ML count."""
    recompra = _with_used(RECOMPRA, 1)
    new_foll = _with_used(NEW_FOLL, 1)
    early = line(30, "30000", "400000", sold_at=SOLD.replace(hour=10))
    mid = line(31, "30000", "400000", sold_at=SOLD.replace(hour=11))
    late = line(32, "30000", "400000", sold_at=SOLD.replace(hour=12))
    got = attribute([late, mid, early], [recompra, new_foll], picks={})
    # Same start: inside the "has room" tier the lowest id (Recompra) fills first; then NEW FOLL; then, both full,
    # the largest ML count (a tie: the oldest rule again, Recompra).
    assert [got[(n, 0, 0)].campaign_id for n in (30, 31, 32)] == [
        RECOMPRA.campaign_id,
        NEW_FOLL.campaign_id,
        RECOMPRA.campaign_id,
    ]


def test_a_campaign_ml_never_read_comes_after_one_with_room_and_before_a_full_one() -> None:
    seed = _with_used(RECOMPRA, None)
    full = _with_used(NEW_FOLL, 0)
    got = attribute([line(40, "30000", "400000")], [seed, full], picks={})[(40, 0, 0)]
    assert got.campaign_id == RECOMPRA.campaign_id
    roomy = _with_used(NEW_FOLL, 3)
    got = attribute([line(41, "30000", "400000")], [seed, roomy], picks={})[(41, 0, 0)]
    assert got.campaign_id == NEW_FOLL.campaign_id


def test_with_no_ml_count_on_any_candidate_the_oldest_rule_stays() -> None:
    got = attribute([line(50, "30000", "400000")], CAMPAIGNS, picks={})[(50, 0, 0)]
    assert (got.how, got.campaign_id) == (OLDEST, RECOMPRA.campaign_id)


def test_a_manual_pick_counts_against_the_campaigns_ml_room() -> None:
    """A pick fills the campaign's room like an automatic sale: Recompra used once, picked once, so a tied sale goes
    to NEW FOLL."""
    recompra = _with_used(RECOMPRA, 1)
    new_foll = _with_used(NEW_FOLL, 5)
    lines = [line(60, "30000", "400000"), line(61, "30000", "400000")]
    got = attribute(lines, [recompra, new_foll], picks={(60, 0, 0): RECOMPRA.campaign_id})
    assert (got[(60, 0, 0)].how, got[(60, 0, 0)].campaign_id) == ("manual", RECOMPRA.campaign_id)
    assert got[(61, 0, 0)].campaign_id == NEW_FOLL.campaign_id


def test_the_lines_of_one_tied_sale_all_go_to_the_same_campaign() -> None:
    """One coupon per sale: a sale with two tied items takes Recompra's only ML use once; its second line must not
    spill to NEW FOLL because the first one filled the room (the Métricas cost and aportes are per line)."""
    recompra = _with_used(RECOMPRA, 1)
    new_foll = _with_used(NEW_FOLL, 5)
    first = line(70, "30000", "400000")
    second = CouponLine(
        order_id=70,
        detail_index=0,
        item_index=1,
        sold_at=SOLD,
        amount_seller=Decimal("30000"),
        amount_total=Decimal("30000"),
        base=Decimal("400000"),
    )
    got = attribute([first, second], [recompra, new_foll], picks={})
    assert got[(70, 0, 0)].campaign_id == got[(70, 0, 1)].campaign_id == RECOMPRA.campaign_id


def test_a_campaign_whose_cap_is_below_the_coupon_is_not_a_candidate() -> None:
    """gbs round 2, orders 2000020134103286 and 2000020169709722: a $30.000 coupon on a $250.000 cart is 12 %, FOLL's
    and Carritos' percentage, but both cap at $24.000 and ML never charges above a cap. Only NEW FOLL (15 %, cap
    30.000) can have given it; with FOLL and Carritos counted the ML tie-break sent them to FOLL, and NEW FOLL ended
    60.000 under ML's consumed budget and FOLL 60.000 over it."""
    carritos = CampaignRule(1996242, DEC, JAN, Decimal("12"), Decimal("24000"), Decimal("164889"), used_coupons=0)
    foll = _with_used(FOLL, 12)
    new_foll = _with_used(NEW_FOLL, 209)
    got = attribute([line(80, "30000", "250000")], [carritos, foll, new_foll], picks={})[(80, 0, 0)]
    assert (got.how, got.campaign_id, got.candidates) == ("auto", NEW_FOLL.campaign_id, (NEW_FOLL.campaign_id,))


# PR 2832 round 2: ML's `used_coupons` counts distinct buyers (gbs: 217 orders of 209 buyers, ML 209).
def _bought(order_id: int, buyer: int, amount: str = "30000", base: str = "400000", hour: int = 15) -> CouponLine:
    return replace(line(order_id, amount, base, sold_at=SOLD.replace(hour=hour)), buyer_id=buyer)


def test_the_room_counts_buyers_not_orders() -> None:
    """Recompra has two uses by ML; one buyer's two 10 % orders are one of them, so another buyer's capped sale fits."""
    recompra, new_foll = _with_used(RECOMPRA, 2), _with_used(NEW_FOLL, 0)
    third = _with_used(CampaignRule(1996400, DEC, JAN, Decimal("15"), Decimal("30000")), 9)
    lines = [_bought(1, 7, "3376.8", "33768"), _bought(2, 7, "5000", "50000"), _bought(3, 8)]
    got = attribute(lines, [recompra, new_foll, third], picks={})
    assert got[(3, 0, 0)].campaign_id == RECOMPRA.campaign_id


def test_a_buyer_already_in_a_full_campaign_still_fits() -> None:
    recompra, new_foll = _with_used(RECOMPRA, 1), _with_used(NEW_FOLL, 9)
    lines = [_bought(1, 7, hour=10), _bought(2, 7, hour=12), _bought(3, 8, hour=11)]
    got = attribute(lines, [recompra, new_foll], picks={})
    assert [got[(n, 0, 0)].campaign_id for n in (1, 2, 3)] == [
        RECOMPRA.campaign_id,
        RECOMPRA.campaign_id,
        NEW_FOLL.campaign_id,
    ]


def test_a_pick_into_a_campaign_not_live_at_the_sale_takes_no_room() -> None:
    november = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
    recompra, new_foll = _with_used(RECOMPRA, 1), _with_used(NEW_FOLL, 9)
    picked = line(1, "7000", "100000", sold_at=november)
    got = attribute([picked, line(2, "30000", "400000")], [recompra, new_foll], picks={(1, 0, 0): 1996224})
    assert got[(1, 0, 0)].campaign_id == RECOMPRA.campaign_id
    assert got[(2, 0, 0)].campaign_id == RECOMPRA.campaign_id
