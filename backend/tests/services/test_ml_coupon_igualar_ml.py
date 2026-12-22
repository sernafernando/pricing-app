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
