"""ml-coupon-campaigns S1/S8: the Cupones tab's per-campaign cross-check. "Según ML" is the stored campaign (used
coupons, budget - remaining); "Según nuestras ventas" counts the seller-funded coupon lines attributed to it over the
campaign's whole life; "Diferencia" is ours minus ML's. Lines the oldest-campaign rule decided (owner 21/12) count in
that campaign and are listed for a pick, with their candidates; lines with no campaign are listed apart. Invented data."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.ml_ads import MlAdsCampaignContribution
from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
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


def sale(
    db,
    order_id: int,
    price: str,
    coupon: str,
    *,
    seller: bool = True,
    payment: str = "approved",
    refunded: str = "0",
    approved_at: datetime = SOLD,
) -> None:
    """One sale with its coupon line and one payment (as `ml_payments_ops` stores it), dated by its approval. A
    seller-funded coupon is the payment's `coupon_fee` charge (what ML bills the seller); an ML-funded one has none."""
    paid = Decimal(price) - Decimal(coupon)
    db.add(
        MlPaymentOps(
            payment_id=order_id * 10,
            order_id=order_id,
            status=payment,
            transaction_amount=paid,
            transaction_amount_refunded=Decimal(refunded),
            date_approved=approved_at if payment in ("approved", "refunded", "in_mediation") else None,
        )
    )
    if seller:
        db.add(MlPaymentCharge(payment_id=order_id * 10, name="coupon_fee", type="coupon", amount=Decimal(coupon)))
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
    campaign(db, 1996224, "Recompra", "10", "30000", "1500000", "1500000", 1)
    sale(db, 1, "100000", "15000")  # 15 %: NEW FOLL only
    sale(db, 2, "100000", "15000")  # 15 %: NEW FOLL only
    sale(db, 3, "400000", "30000")  # cap of both, both with ML room: the oldest (same start: the lowest id, Recompra)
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
    assert (rows[1996224].our_orders, rows[1996224].our_amount, rows[1996224].diff_orders) == (1, Decimal("30000"), 0)
    assert got.synced_at == SYNC


def test_lines_the_rule_decided_and_lines_with_no_campaign_are_listed_for_a_pick(db) -> None:
    seed(db)
    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    pending = {(p.order_id, p.how): (p.campaign_id, p.candidates) for p in got.pending}
    # Both have ML room (Recompra 1 used, NEW FOLL 3 used and 2 sales of its own): the oldest of them, decided by ML.
    assert pending == {(3, "ml_used"): (1996224, (1996224, 1996251)), (4, "none"): (None, ())}
    assert (got.por_regla_orders, got.sin_asignar_orders) == (1, 1)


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


def test_a_cancelled_order_is_not_counted(db) -> None:
    """verify-2628 (1): like the Cupones report (`cupones.py`), only orders with a payment in a relevant status count,
    dated by the payment's approval: a cancelled order (its payment cancelled) is neither ours nor pending."""
    seed(db)
    sale(db, 6, "100000", "15000", payment="cancelled")
    sale(db, 9, "400000", "30000", payment="rejected")  # would be ambiguous
    db.commit()

    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    new_foll = {r.campaign_id: r for r in got.campaigns}[1996251]
    assert (new_foll.our_orders, new_foll.refunded_orders) == (2, 0)
    assert {p.order_id for p in got.pending} == {3, 4}


def test_refunded_orders_count_apart_and_a_partial_refund_counts_the_coupon_net(db) -> None:
    """verify-2628 (1): a refunded order is shown as devuelta (to reconcile with ML), not in "Según nuestras
    ventas"; a partial refund keeps the order and counts the coupon net of the refunded share."""
    seed(db)
    sale(db, 7, "100000", "15000", payment="refunded", refunded="85000")
    sale(db, 8, "100000", "15000", refunded="42500")  # half of the 85.000 paid
    db.commit()

    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    new_foll = {r.campaign_id: r for r in got.campaigns}[1996251]
    assert (new_foll.our_orders, new_foll.our_amount) == (3, Decimal("37500"))
    assert (new_foll.refunded_orders, new_foll.refunded_amount) == (1, Decimal("15000"))
    assert got.devueltas_orders == 1


def test_the_sale_is_dated_by_its_payment_approval(db) -> None:
    seed(db)
    late = datetime(2027, 1, 2, 15, 0, tzinfo=timezone.utc)  # approved after the campaigns ended
    sale(db, 10, "100000", "7000", approved_at=late)
    db.commit()

    december = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))
    january = report.campaigns_report(db, date(2027, 1, 1), date(2027, 1, 31))

    assert 10 not in {p.order_id for p in december.pending}
    assert 10 in {p.order_id for p in january.pending}


def test_ml_figures_cover_the_whole_campaign_life_when_the_range_cuts_it(db) -> None:
    seed(db)
    cut = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 10)).campaigns
    whole = report.campaigns_report(db, date(2026, 12, 1), date(2027, 1, 31)).campaigns
    assert all(c.range_cuts_campaign for c in cut)
    assert not any(c.range_cuts_campaign for c in whole)


def _aporte(db, number: int, kind: str, value: str, *, settlement=None, deleted: bool = False) -> None:
    db.add(
        MlAdsCampaignContribution(
            channel="coupon",
            advertiser_id=111,
            campaign_id=number,
            kind=kind,
            value=Decimal(value),
            settlement=settlement,
            date_from=date(2026, 12, 1),
            date_to=date(2026, 12, 31),
            brand="TP-Link",
            created_by_id=7,
            updated_by_id=7,
            deleted_at=SYNC if deleted else None,
            deleted_by_id=7 if deleted else None,
        )
    )
    db.commit()


def test_attributed_daily_is_the_seller_funded_cost_of_each_campaign_per_sale_day(db) -> None:
    seed(db)
    got = report.attributed_daily(db, {1996251, 1996224}, date(2026, 12, 1), date(2026, 12, 31))

    # NEW FOLL: orders 1 and 2; Recompra: order 3 (both caps, the oldest). Order 4 has no campaign, 5 is ML-funded.
    assert got == {(1996251, date(2026, 12, 6)): Decimal("30000"), (1996224, date(2026, 12, 6)): Decimal("30000")}
    assert report.attributed_daily(db, {1996251}, date(2026, 12, 7), date(2026, 12, 31)) == {}


def test_each_campaign_nets_its_cost_with_its_live_aportes(db) -> None:
    seed(db)
    _aporte(db, 1996251, "percentage", "10")
    _aporte(db, 1996224, "fixed_amount", "5000", settlement="refund_difference", deleted=True)
    got = report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 31))

    rows = {r.campaign_id: r for r in got.campaigns}
    assert (rows[1996251].aportes, rows[1996251].net_amount) == (Decimal("3000"), Decimal("27000"))
    # Recompra's only aporte is deleted: order 3's coupon stays whole.
    assert (rows[1996224].aportes, rows[1996224].net_amount) == (Decimal("0"), Decimal("30000"))


# ---- verify-2628b regressions: our side counts sales as the Cupones report does, aportes included ----------------
DECEMBER = (date(2026, 12, 1), date(2026, 12, 31))


def _new_foll(db):
    return {r.campaign_id: r for r in report.campaigns_report(db, *DECEMBER).campaigns}[1996251]


def test_a_cancelled_order_is_not_counted_nor_does_it_take_aportes(db) -> None:
    seed(db)
    sale(db, 6, "100000", "15000", payment="cancelled")
    db.query(MlOrdersOps).filter(MlOrdersOps.order_id == 6).update({"status": "cancelled"})
    db.commit()

    assert (_new_foll(db).our_orders, _new_foll(db).our_amount) == (2, Decimal("30000"))
    assert report.attributed_daily(db, {1996251}, *DECEMBER) == {(1996251, date(2026, 12, 6)): Decimal("30000")}


def test_an_order_with_an_approved_and_a_cancelled_payment_counts_once(db) -> None:
    seed(db)
    sale(db, 6, "100000", "15000")
    db.add(
        MlPaymentOps(
            payment_id=61, order_id=6, status="cancelled", transaction_amount=Decimal("85000"), date_approved=None
        )
    )
    db.commit()

    assert (_new_foll(db).our_orders, _new_foll(db).our_amount) == (3, Decimal("45000"))
    assert report.attributed_daily(db, {1996251}, *DECEMBER) == {(1996251, date(2026, 12, 6)): Decimal("45000")}


def test_a_sale_in_mediation_counts_and_a_full_refund_comes_apart(db) -> None:
    seed(db)
    sale(db, 6, "100000", "15000", payment="in_mediation")
    sale(db, 7, "100000", "15000", payment="refunded", refunded="85000")
    db.commit()

    row = _new_foll(db)
    assert (row.our_orders, row.our_amount) == (3, Decimal("45000"))
    assert (row.refunded_orders, row.refunded_amount) == (1, Decimal("15000"))
    assert report.attributed_daily(db, {1996251}, *DECEMBER) == {(1996251, date(2026, 12, 6)): Decimal("45000")}


def test_a_partial_refund_counts_the_coupon_net_in_the_aportes_spend_too(db) -> None:
    seed(db)
    sale(db, 8, "100000", "15000", refunded="42500")  # half of the 85.000 paid
    db.commit()

    assert _new_foll(db).our_amount == Decimal("37500")
    assert report.attributed_daily(db, {1996251}, *DECEMBER) == {(1996251, date(2026, 12, 6)): Decimal("37500")}


def test_an_open_ended_contribution_date_does_not_overflow_the_daily_read(db) -> None:
    """GGA on A2: a `date_to` of 9999-12-31 (or an open campaign life) must not overflow the day bounds."""
    seed(db)
    got = report.attributed_daily(db, {1996251}, date(2026, 12, 1), date(9999, 12, 31))
    assert got == {(1996251, date(2026, 12, 6)): Decimal("30000")}


def test_aportes_cover_only_the_cost_counted_in_the_row_of_a_campaign_with_no_end(db) -> None:
    """GGA on A2: with no `finish_date` our amount stops at the range's end; its aportes must stop there too."""
    seed(db)
    db.query(MlCouponCampaign).filter(MlCouponCampaign.campaign_id == 1996251).update({"finish_date": None})
    sale(db, 11, "100000", "15000", approved_at=datetime(2027, 1, 5, 15, 0, tzinfo=timezone.utc))
    db.add(
        MlAdsCampaignContribution(
            channel="coupon",
            advertiser_id=111,
            campaign_id=1996251,
            kind="percentage",
            value=Decimal("10"),
            date_from=date(2026, 12, 1),
            date_to=date(2027, 1, 31),
            brand="TP-Link",
            created_by_id=7,
            updated_by_id=7,
        )
    )
    db.commit()

    row = {r.campaign_id: r for r in report.campaigns_report(db, *DECEMBER).campaigns}[1996251]
    assert (row.our_amount, row.aportes, row.net_amount) == (Decimal("30000"), Decimal("3000"), Decimal("27000"))
