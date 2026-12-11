"""ml-coupon-campaigns S4/S5b: each coupon campaign's aportes over the board range, spread onto its attributed sold
lines in proportion to each line's net seller-funded coupon. Lines waiting for a pick, "Sin asignar" lines and
ML-funded coupons take nothing. Invented data (the Cupones report tests' seed)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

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

    # 10 % of each NEW FOLL line's 15.000 coupon; order 3 waits for a pick, 4 is "Sin asignar", 5 is ML-funded.
    assert got == {(1, "MLA1"): Decimal("1500"), (2, "MLA1"): Decimal("1500")}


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
