"""ml-coupon-campaigns S4/S5b: each coupon campaign's aportes over the board range, spread onto its attributed sold
lines in proportion to each line's net seller-funded coupon. A line several campaigns match goes to the oldest (owner
21/12) and takes its aportes; "Sin asignar" lines and ML-funded coupons take nothing. Invented data (the Cupones report tests' seed)."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentOps
from app.services.ml_coupon_campaigns import report
from app.services.ml_coupon_campaigns.line_aportes import line_aportes
from tests.services.test_ml_coupon_campaigns_report import _aporte, campaign, sale, seed

DESDE, HASTA = date(2026, 12, 1), date(2026, 12, 31)


def test_no_live_coupon_contribution_means_no_line_takes_aportes(db) -> None:
    seed(db)
    _aporte(db, 1996251, "percentage", "10", deleted=True)

    assert line_aportes(db, DESDE, HASTA) == {}


def test_a_percentage_aporte_goes_to_each_attributed_line_by_its_coupon(db) -> None:
    seed(db)
    _aporte(db, 1996251, "percentage", "10")

    got = line_aportes(db, DESDE, HASTA)

    # 10 % of each NEW FOLL line's 15.000 coupon; order 3 went to Recompra, 4 is "Sin asignar", 5 is ML-funded.
    assert got == {(1, "MLA1"): Decimal("1500"), (2, "MLA1"): Decimal("1500")}


def test_a_line_the_oldest_campaign_rule_decided_takes_that_campaigns_aporte(db) -> None:
    """Order 3 matches both caps; Recompra and NEW FOLL started together, so the lowest id (Recompra) takes it."""
    seed(db)
    _aporte(db, 1996224, "percentage", "10")

    assert line_aportes(db, DESDE, HASTA) == {(3, "MLA1"): Decimal("3000")}


def test_a_fixed_aporte_is_spread_in_proportion_to_each_line_net_coupon(db) -> None:
    seed(db)
    sale(db, 6, "50000", "7500")  # 15 %: NEW FOLL, half the coupon of orders 1 and 2
    db.commit()
    _aporte(db, 1996251, "fixed_amount", "4500", settlement="full")

    got = line_aportes(db, DESDE, HASTA)

    assert {key: value.quantize(Decimal("0.01")) for key, value in got.items()} == {
        (1, "MLA1"): Decimal("1800.00"),
        (2, "MLA1"): Decimal("1800.00"),
        (6, "MLA1"): Decimal("900.00"),
    }
    assert sum(got.values()) == Decimal("4500")


def test_a_range_outside_the_contribution_takes_nothing(db) -> None:
    seed(db)
    _aporte(db, 1996251, "percentage", "10")

    assert line_aportes(db, date(2026, 11, 1), date(2026, 11, 30)) == {}


def test_three_equal_lines_sum_exactly_to_the_aporte(db) -> None:
    """verify-2645: each line is cut to 6 decimals (the board's figure) and the remainder goes to the last line, so
    100 over 3 equal lines sums to 100.00, not 99.999999."""
    seed(db)
    sale(db, 6, "100000", "15000")  # NEW FOLL, the same coupon as orders 1 and 2
    db.commit()
    _aporte(db, 1996251, "fixed_amount", "100", settlement="full")

    got = line_aportes(db, DESDE, HASTA)

    assert len(got) == 3
    assert all(value == value.quantize(Decimal("0.000001")) for value in got.values())
    assert sum(got.values()) == Decimal("100.00")


def test_only_the_coupon_sales_are_read_and_once(db, monkeypatch) -> None:
    """Métricas slow (owner 30/12): a month's payments were read twice, for the contribution's span and for the board's
    range, to keep the few sales with a coupon."""
    seed(db)
    _aporte(db, 1996251, "percentage", "10")
    reads = []
    whole = report._sales

    def spy(*args, **kwargs):
        reads.append(whole(*args, **kwargs))
        return reads[-1]

    monkeypatch.setattr(report, "_sales", spy)

    # The board's range starts before the campaign and the contribution's span: still one read.
    got = line_aportes(db, date(2026, 11, 15), HASTA)

    assert got == {(1, "MLA1"): Decimal("1500"), (2, "MLA1"): Decimal("1500")}
    assert [sorted(sales) for sales in reads] == [[1, 2, 3, 4]]  # order 5's coupon is ML's


def test_the_rounding_remainder_goes_to_the_last_order_however_they_were_stored(db) -> None:
    seed(db)
    for order_id in (10, 7, 9, 8):
        sale(db, order_id, "100000", "15000")
    db.commit()
    _aporte(db, 1996251, "fixed_amount", "100.01", settlement="full")

    got = line_aportes(db, DESDE, HASTA)

    # 100.01 over six equal lines: 16.668333 each, and the last order holds the two millionths left.
    assert {order_id: value for (order_id, _), value in got.items()} == {
        **{order_id: Decimal("16.668333") for order_id in (1, 2, 7, 8, 9)},
        10: Decimal("16.668335"),
    }


def _random_world(db, rng: random.Random) -> None:
    """Campaigns ML counted and not, with open and closed lives, and sales of every kind over three months."""

    def day() -> datetime:
        return datetime(2026, 10, 1, 3, tzinfo=timezone.utc) + timedelta(hours=rng.randrange(24 * 92))

    for number in range(1, 9):
        campaign(db, number, f"C{number}", rng.choice(["10", "15"]), "30000", "0", "0", rng.randrange(4))
        db.flush()
        start, finish = sorted((day(), day()))
        row = db.query(MlCouponCampaign).filter(MlCouponCampaign.campaign_id == number).one()
        row.start_date = None if rng.random() < 0.15 else start
        row.finish_date = None if rng.random() < 0.15 else finish
        row.used_coupons = None if rng.random() < 0.3 else row.used_coupons
    for order_id in rng.sample(range(1, 400), 90):
        price, coupon = rng.choice(
            [("400000", "30000"), ("100000", "15000"), ("100000", "10000"), ("33333", "4999.95"), ("90000", "700")]
        )
        payment, refunded = rng.choice(
            [("approved", "0")] * 4 + [("approved", "1000"), ("refunded", "0"), ("rejected", "0")]
        )
        sale(
            db,
            order_id,
            price,
            coupon,
            seller=rng.random() < 0.8,
            payment=payment,
            refunded=refunded,
            approved_at=day(),
        )
        db.flush()
        order = db.query(MlOrdersOps).filter(MlOrdersOps.order_id == order_id).one()
        order.status = rng.choice(["paid"] * 6 + ["cancelled"])
        order.buyer_id = rng.randrange(1, 40)
        order.pack_id = rng.choice([None, None, rng.randrange(1000, 1010)])
        if rng.random() < 0.15:
            picked = rng.choice([None, rng.randrange(1, 9)])
            db.add(
                MlCouponAssignment(
                    order_id=order_id, detail_index=0, item_index=0, campaign_id=picked, assigned_by_id=1
                )
            )
        if payment != "rejected" and rng.random() < 0.2:
            # A second payment, approved later: it dates the sale.
            db.add(
                MlPaymentOps(
                    payment_id=order_id * 10 + 1,
                    order_id=order_id,
                    status="approved",
                    transaction_amount=Decimal("500"),
                    date_approved=day(),
                )
            )
    db.commit()


@pytest.mark.parametrize("seed_number", range(12))
def test_one_read_decides_each_range_exactly_as_reading_it_alone(db, seed_number) -> None:
    """`CouponLines` against `attributed_lines`, which reads every sale of each range: the same lines, in the same
    order, with the same attribution and sale figures, whatever was read before."""
    rng = random.Random(seed_number)
    _random_world(db, rng)
    rules = [report._rule(c) for c in db.query(MlCouponCampaign).all()]

    def some_range() -> tuple[datetime | None, datetime | None]:
        lo, hi = sorted(date(2026, 9, 25) + timedelta(days=rng.randrange(105)) for _ in range(2))
        start, end = report._bounds(lo, hi)
        return (None if rng.random() < 0.1 else start, None if rng.random() < 0.1 else end)

    ranges = [some_range() for _ in range(8)]
    source = report.CouponLines(db, rules, *ranges[-1])
    for asked in ranges:
        lines, sales, attributed = report.attributed_lines(db, *asked, rules)
        got_lines, got_sales, got = source.attributed(*asked)
        assert got_lines == lines
        assert list(got.items()) == list(attributed.items())
        assert got_sales == {line.order_id: sales[line.order_id] for line in lines}
