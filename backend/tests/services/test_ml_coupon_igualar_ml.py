"""cupones-igualar-ml (gbs comparison 22/12: 0/70 cells equal to ML's coupon screen). A sale two campaigns match goes
to the one ML's own count of used coupons points to (S1), and that decision is the same whatever range is asked (S2):
ML's count covers the campaign's whole life. Invented data shaped like December's Recompra / NEW FOLL case."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.ml_coupon_campaign import MlCouponCampaign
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
