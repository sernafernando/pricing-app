"""ml-coupon-campaigns S1/S8: the Cupones tab's per-campaign cross-check. "Según ML" is the stored campaign (used
coupons, budget - remaining); "Según nuestras ventas" counts the seller-funded coupon lines attributed to it over the
campaign's whole life; "Diferencia" is ours minus ML's. Lines waiting for a pick and lines with no campaign are listed
apart, with their candidates. Invented data."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.services.ml_coupon_campaigns import report

SYNC = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
SOLD = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)


def campaign(db, number: int, name: str, pct: str, cap: str, budget: str, remaining: str, used: int) -> None:
    db.add(
        MlCouponCampaign(
            campaign_id=number,
            ml_id=f"C-MLA{number}",
            seller_id=111,
            name=name,
            status="started",
            percentage=Decimal(pct),
            max_discount=Decimal(cap),
            start_date=datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc),
            finish_date=datetime(2027, 1, 1, 2, 59, 59, tzinfo=timezone.utc),
            budget=Decimal(budget),
            remaining_budget=Decimal(remaining),
            used_coupons=used,
            synced_at=SYNC,
        )
    )


def sale(db, order_id: int, price: str, coupon: str, *, seller: bool = True) -> None:
    db.add(
        MlOrdersOps(
            order_id=order_id,
            status="paid",
            date_created=SOLD,
            ml_last_updated=SOLD,
            seller_id=111,
            total_amount=Decimal(price),
        )
    )
    db.add(MlOrderItemOps(order_id=order_id, item_id="MLA1", quantity=1, unit_price=Decimal(price)))
    db.add(
        MlOrderDiscountLine(
            order_id=order_id,
            detail_index=0,
            item_index=0,
            type="coupon",
            item_id="MLA1",
            quantity=1,
            amount_seller=Decimal(coupon) if seller else Decimal("0"),
            amount_total=Decimal(coupon),
        )
    )


def seed(db) -> None:
    campaign(db, 1996251, "TO NEW FOLL", "15", "30000", "6000000", "5970000", 3)
    campaign(db, 1996224, "Recompra", "10", "30000", "1500000", "1500000", 0)
    sale(db, 1, "100000", "15000")  # 15 %: NEW FOLL only
    sale(db, 2, "100000", "15000")  # 15 %: NEW FOLL only
    sale(db, 3, "400000", "30000")  # cap of both: waits for a pick
    sale(db, 4, "100000", "7000")  # no match: Sin asignar
    sale(db, 5, "100000", "15000", seller=False)  # ML-funded: not ours
    db.commit()


def test_each_campaign_side_by_side_with_our_sales_and_the_difference(db) -> None:
    seed(db)
    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    rows = {r.campaign_id: r for r in got.campaigns}
    new_foll = rows[1996251]
    assert (new_foll.name, new_foll.ml_id) == ("TO NEW FOLL", "C-MLA1996251")
    assert (new_foll.ml_used_coupons, new_foll.ml_consumed) == (3, Decimal("30000"))
    assert (new_foll.our_orders, new_foll.our_amount) == (2, Decimal("30000"))
    assert (new_foll.diff_orders, new_foll.diff_amount) == (-1, Decimal("0"))
    assert (rows[1996224].our_orders, rows[1996224].diff_orders) == (0, 0)
    assert got.synced_at == SYNC


def test_lines_waiting_for_a_pick_and_lines_with_no_campaign_are_listed_apart(db) -> None:
    seed(db)
    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    pending = {(p.order_id, p.how): p.candidates for p in got.pending}
    assert pending == {(3, "ambiguous"): (1996224, 1996251), (4, "none"): ()}
    assert (got.por_elegir_orders, got.sin_asignar_orders) == (1, 1)


def test_a_pick_moves_the_line_to_its_campaign_and_the_newest_pick_wins(db) -> None:
    seed(db)
    db.add(MlCouponAssignment(order_id=3, detail_index=0, item_index=0, campaign_id=1996224, assigned_by_id=7))
    db.add(MlCouponAssignment(order_id=3, detail_index=0, item_index=0, campaign_id=1996251, assigned_by_id=7))
    db.commit()
    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    rows = {r.campaign_id: r for r in got.campaigns}
    assert (rows[1996251].our_orders, rows[1996251].our_amount) == (3, Decimal("60000"))
    assert rows[1996224].our_orders == 0
    assert {p.order_id for p in got.pending} == {4}


def test_a_campaign_outside_the_range_is_not_listed(db) -> None:
    seed(db)
    assert report.campaigns_report(db, date(2026, 11, 1), date(2026, 11, 30)).campaigns == []


def test_a_campaign_with_no_start_does_not_read_the_whole_coupon_history(db) -> None:
    """An open start must not widen the read past the range: an old line stays out of the pending list."""
    campaign(db, 1, "Sin inicio", "15", "30000", "100", "100", 0)
    db.flush()
    db.query(MlCouponCampaign).filter(MlCouponCampaign.campaign_id == 1).update({"start_date": None})
    db.add(
        MlOrdersOps(
            order_id=9,
            status="paid",
            date_created=datetime(2025, 1, 10, 15, 0, tzinfo=timezone.utc),
            ml_last_updated=SOLD,
            seller_id=111,
            total_amount=Decimal("100000"),
        )
    )
    db.add(
        MlOrderDiscountLine(
            order_id=9,
            detail_index=0,
            item_index=0,
            type="coupon",
            item_id="MLA1",
            quantity=1,
            amount_seller=Decimal("7000"),
            amount_total=Decimal("7000"),
        )
    )
    db.commit()

    lines_read: list = []
    original = report._lines

    def spy(db_, lo, hi, order_ids=None):
        lines_read.append((lo, hi))
        return original(db_, lo, hi, order_ids)

    report._lines = spy
    try:
        report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))
    finally:
        report._lines = original
    assert lines_read[0][0] is not None
