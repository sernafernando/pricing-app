"""ml-coupon-campaigns S4/S5b: each coupon campaign's aportes over the board range, spread onto its attributed sold
lines in proportion to each line's net seller-funded coupon. A line several campaigns match goes to the oldest (owner
21/12) and takes its aportes; "Sin asignar" lines and ML-funded coupons take nothing. Invented data (the Cupones report tests' seed)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentOps
from app.services.ml_coupon_campaigns.line_aportes import line_aportes
from tests.services.test_ml_coupon_campaigns_report import _aporte, sale, seed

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


@pytest.mark.parametrize("cubierta, espera", [(True, {1, 2}), (False, {2})])
def test_a_sale_ml_covered_is_not_a_returned_one(db, cubierta, espera) -> None:
    """ML refunded the buyer with its own money: the sale keeps its coupon (claims-in-total-gauss S4)."""
    seed(db)
    _aporte(db, 1996251, "percentage", "10")
    db.query(MlOrdersOps).filter_by(order_id=1).update({"status": "cancelled", "covered_by_marketplace": cubierta})
    pago = db.query(MlPaymentOps).filter_by(order_id=1).one()
    pago.status, pago.transaction_amount_refunded = "refunded", pago.transaction_amount
    detalle = "bpp_covered" if cubierta else "bpp_refunded"
    db.query(MlOrdersOps).filter_by(order_id=1).update(
        {"raw_order": {"payments": [{"id": pago.payment_id, "status_detail": detalle}]}}
    )
    db.commit()

    assert {order_id for order_id, _mla in line_aportes(db, DESDE, HASTA)} == espera


def test_only_the_payment_ml_covered_keeps_its_coupon(db) -> None:
    """Two payments of the same amount, one covered: half of the sale was really given back."""
    seed(db)
    _aporte(db, 1996251, "percentage", "10")
    pago = db.query(MlPaymentOps).filter_by(order_id=1).one()
    pago.status, pago.transaction_amount_refunded = "refunded", pago.transaction_amount
    db.add(
        MlPaymentOps(
            payment_id=99,
            order_id=1,
            status="refunded",
            transaction_amount=pago.transaction_amount,
            transaction_amount_refunded=pago.transaction_amount,
            date_approved=pago.date_approved,
        )
    )
    payments = [{"id": pago.payment_id, "status_detail": "bpp_covered"}, {"id": 99, "status_detail": "refunded"}]
    db.query(MlOrdersOps).filter_by(order_id=1).update(
        {"status": "cancelled", "covered_by_marketplace": True, "raw_order": {"payments": payments}}
    )
    db.commit()

    assert line_aportes(db, DESDE, HASTA)[(1, "MLA1")] == Decimal("750")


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
