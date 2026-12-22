"""cupones-igualar-ml (gbs comparison 22/12: 0/70 cells equal to ML's coupon screen). A sale two campaigns match goes
to the one ML's own count of used coupons points to (S1), and that decision is the same whatever range is asked (S2):
ML's count covers the campaign's whole life. Invented data shaped like December's Recompra / NEW FOLL case."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.services.ml_coupon_campaigns import report
from tests.services.test_ml_coupon_campaigns_report import SYNC, sale

EARLY = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
LATE = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)


def campaign(db, number: int, name: str, pct: str, used: int) -> None:
    db.add(
        MlCouponCampaign(
            campaign_id=number,
            ml_id=f"C-MLA{number}",
            seller_id=111,
            name=name,
            status="started",
            percentage=Decimal(pct),
            max_discount=Decimal("30000"),
            start_date=datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc),
            finish_date=datetime(2027, 1, 1, 2, 59, 59, tzinfo=timezone.utc),
            budget=Decimal("6000000"),
            remaining_budget=Decimal("5000000"),
            used_coupons=used,
            synced_at=SYNC,
        )
    )


def seed(db) -> None:
    campaign(db, 1996251, "TO NEW FOLL", "15", 209)
    campaign(db, 1996224, "Recompra", "10", 1)
    sale(db, 1, "400000", "30000", approved_at=EARLY)  # capped: matches both
    sale(db, 2, "33768", "3376.8", approved_at=LATE)  # 10 %: Recompra's one use
    db.commit()


def test_a_capped_sale_goes_to_the_campaign_ml_counted_whatever_the_range(db) -> None:
    seed(db)
    whole = {
        r.campaign_id: r.our_orders
        for r in report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31)).campaigns
    }
    assert whole == {1996251: 1, 1996224: 1}
    # 1-10 Dec does not hold Recompra's own sale of the 20th, yet ML's count of one is already Recompra's.
    early = {
        r.campaign_id: r.our_orders
        for r in report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 10)).campaigns
    }
    assert early == {1996251: 1, 1996224: 0}
    pending = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 10)).pending
    assert [(p.order_id, p.how, p.campaign_id) for p in pending] == [(1, "ml_used", 1996251)]


def test_the_metrics_daily_cost_follows_the_same_decision(db) -> None:
    seed(db)
    daily = report.attributed_daily(db, {1996251, 1996224}, date(2026, 12, 1), date(2026, 12, 10))
    assert daily == {(1996251, date(2026, 12, 6)): Decimal("30000.00")}


def test_a_refunded_sale_does_not_take_the_room_ml_counted(db) -> None:
    """ML's figures leave refunded sales out (gbs round 2: the consumed budget matches without them), so Recompra's
    refunded 10 % sale leaves its one use free for the capped sale, which both campaigns match."""
    campaign(db, 1996251, "TO NEW FOLL", "15", 0)
    campaign(db, 1996224, "Recompra", "10", 1)
    campaign(db, 1996300, "Otra 15", "15", 5)
    sale(db, 1, "33768", "3376.8", payment="refunded", refunded="30391.2", approved_at=EARLY)
    sale(db, 2, "400000", "30000", approved_at=LATE)
    db.commit()
    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))
    assert {r.campaign_id: r.our_orders for r in got.campaigns} == {1996251: 0, 1996224: 1, 1996300: 0}


def test_the_decision_holds_through_a_chain_of_overlapping_campaigns(db) -> None:
    """The range touches A and B; C, over before it, overlaps B. C's one use is its own sale, so the sale B and C match
    fills B, and the range's sale, which A and B match, is A's. Reading C only in part would give it to B."""

    def live(number: int, pct: str, used: int, start: datetime, finish: datetime) -> None:
        campaign(db, number, f"C{number}", pct, used)
        db.flush()
        row = db.query(MlCouponCampaign).filter(MlCouponCampaign.campaign_id == number).one()
        row.start_date, row.finish_date = start, finish

    def day(month: int, number: int) -> datetime:
        return datetime(2026, month, number, 15, 0, tzinfo=timezone.utc)

    live(30, "12", 1, day(8, 20), day(9, 20))  # C
    live(20, "15", 1, day(9, 10), day(10, 20))  # B
    live(10, "10", 1, day(10, 1), day(10, 31))  # A
    sale(db, 1, "100000", "12000", approved_at=day(8, 25))  # C's own use
    sale(db, 2, "400000", "30000", approved_at=day(9, 15))  # B and C
    sale(db, 3, "400000", "30000", approved_at=day(10, 10))  # A and B
    db.commit()

    def decided(desde: date, hasta: date) -> dict[int, int]:
        ranged = report.range_sales(db, desde, hasta)
        return {key[0]: a.campaign_id for key, a in ranged.attributed.items()}

    assert decided(date(2026, 8, 1), date(2026, 10, 31)) == {1: 30, 2: 20, 3: 10}
    assert decided(date(2026, 10, 5), date(2026, 10, 15)) == {3: 10}


def _order(db, order_id: int, **values) -> None:
    db.flush()
    db.query(MlOrdersOps).filter(MlOrdersOps.order_id == order_id).update(values)


def _campaign_of(db, desde: date = date(2026, 12, 1), hasta: date = date(2026, 12, 31)) -> dict[int, int | None]:
    return {key[0]: a.campaign_id for key, a in report.range_sales(db, desde, hasta).attributed.items()}


def test_a_pick_outside_the_campaign_dates_does_not_depend_on_the_range(db) -> None:
    """Review S1: a November sale picked into December's Recompra took its room only when the range had November."""
    campaign(db, 1996251, "TO NEW FOLL", "15", 209)
    campaign(db, 1996224, "Recompra", "10", 1)
    sale(db, 1, "100000", "7000", approved_at=datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc))
    sale(db, 2, "400000", "30000", approved_at=EARLY)
    db.add(MlCouponAssignment(order_id=1, detail_index=0, item_index=0, campaign_id=1996224, assigned_by_id=7))
    db.commit()
    assert _campaign_of(db)[2] == _campaign_of(db, date(2026, 11, 1))[2] == 1996224


def test_a_cancelled_sale_takes_no_room(db) -> None:
    campaign(db, 1996251, "TO NEW FOLL", "15", 209)
    campaign(db, 1996224, "Recompra", "10", 1)
    sale(db, 1, "33768", "3376.8", approved_at=EARLY)
    sale(db, 2, "400000", "30000", approved_at=LATE)
    _order(db, 1, status="cancelled")
    db.commit()
    assert _campaign_of(db)[2] == 1996224


def test_the_buyers_come_from_the_orders(db) -> None:
    campaign(db, 1996251, "TO NEW FOLL", "15", 209)
    campaign(db, 1996224, "Recompra", "10", 2)
    for order_id, price, coupon, buyer in [
        (1, "33768", "3376.8", 7),
        (2, "50000", "5000", 7),
        (3, "400000", "30000", 8),
    ]:
        sale(db, order_id, price, coupon)
        _order(db, order_id, buyer_id=buyer)
    db.commit()
    assert _campaign_of(db)[3] == 1996224


def test_the_cap_is_compared_with_the_approved_payments_coupon(db) -> None:
    """Review S3: a refunded payment and the approved one that replaced it each carry the $20.000 coupon_fee; their sum
    is above the cap, the coupon is not. Also with no discount line, when the percentage is read from the fee."""
    campaign(db, 1996251, "TO NEW FOLL", "15", 209)
    for order_id, with_line in [(1, True), (2, False)]:
        sale(db, order_id, "133334", "20000", approved_at=EARLY)
        db.add(
            MlPaymentOps(
                payment_id=order_id * 10 + 1,
                order_id=order_id,
                status="refunded",
                transaction_amount=Decimal("113334"),
                transaction_amount_refunded=Decimal("113334"),
                date_approved=EARLY,
            )
        )
        db.add(MlPaymentCharge(payment_id=order_id * 10 + 1, name="coupon_fee", type="coupon", amount=Decimal("20000")))
        if not with_line:
            db.flush()
            db.query(MlOrderDiscountLine).filter(MlOrderDiscountLine.order_id == order_id).delete()
    db.commit()
    assert _campaign_of(db) == {1: 1996251, 2: 1996251}
    # The cost stays the coupon paid once.
    assert {s.order_id: s.amount for s in report.range_sales(db, date(2026, 12, 1), date(2026, 12, 31)).sales} == {
        1: Decimal("20000.00"),
        2: Decimal("20000.00"),
    }


def _cart(db) -> None:
    """gbs case 4: one cart, two orders, 16.779,74 + 13.220,26 = the $30.000 cap. Neither order reaches it alone."""
    campaign(db, 1996251, "TO NEW FOLL", "15", 209)
    sale(db, 1, "223730", "16779.74", approved_at=EARLY)
    sale(db, 2, "176270", "13220.26", approved_at=LATE)
    for order_id in (1, 2):
        _order(db, order_id, pack_id=2000016457783633, buyer_id=7)
    db.commit()


def test_the_cap_applies_to_the_whole_cart(db) -> None:
    _cart(db)
    assert _campaign_of(db) == {1: 1996251, 2: 1996251}
    # The other order of the cart is read even when the range leaves it out, also with no ML count to widen it.
    db.query(MlCouponCampaign).update({"used_coupons": None})
    db.commit()
    assert _campaign_of(db, date(2026, 12, 6), date(2026, 12, 6)) == {1: 1996251}


def test_a_cart_above_a_campaigns_cap_does_not_take_it(db) -> None:
    """Two 12 % orders of one cart: 18.000 + 12.000 is above FOLL's 24.000 cap, so FOLL cannot have given them."""
    campaign(db, 1996291, "FOLL", "12", 12)
    db.flush()
    db.query(MlCouponCampaign).update({"max_discount": Decimal("24000")})
    sale(db, 1, "150000", "18000", approved_at=EARLY)
    sale(db, 2, "100000", "12000", approved_at=EARLY)
    for order_id in (1, 2):
        _order(db, order_id, pack_id=99)
    db.commit()
    assert _campaign_of(db) == {1: None, 2: None}


def test_the_minimum_purchase_is_checked_on_the_whole_cart(db) -> None:
    """Review R2-1: a $120.000 cart split in two $60.000 orders reaches a $100.000 minimum only as a whole. An order
    alone in its cart, and a cart below the minimum, still do not."""
    campaign(db, 1996251, "Carritos", "15", 209)
    db.flush()
    db.query(MlCouponCampaign).update({"min_purchase_amount": Decimal("100000")})
    for order_id, price, coupon, pack in [
        (1, "60000", "9000", 99),
        (2, "60000", "9000", 99),
        (3, "60000", "9000", None),
        (4, "40000", "6000", 98),
        (5, "40000", "6000", 98),
    ]:
        sale(db, order_id, price, coupon, approved_at=EARLY)
        _order(db, order_id, pack_id=pack)
    db.commit()
    assert _campaign_of(db) == {1: 1996251, 2: 1996251, 3: None, 4: None, 5: None}


def test_a_finished_campaign_with_the_count_pasted_from_ml_takes_its_capped_sales(db) -> None:
    """November: Recompra has the lowest id, so with no counts it took FOL's capped sales; ML's screen says it was used
    once and FOL 474 times."""
    campaign(db, -202611004, "Recompra", "10", 1)
    campaign(db, -202611001, "TO TP-LINK FOL", "15", 474)
    sale(db, 1, "26135", "2613.5", approved_at=EARLY)
    sale(db, 2, "400000", "30000", approved_at=LATE)
    db.commit()
    assert _campaign_of(db) == {1: -202611004, 2: -202611001}
    db.query(MlCouponCampaign).update({"used_coupons": None})
    db.commit()
    assert _campaign_of(db)[2] == -202611004
