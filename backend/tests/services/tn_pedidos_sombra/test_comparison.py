"""The comparison with GBP's own order (tn-pedidos-sombra S3): field by field, ours against GBP's, with an `expected`
flag for the differences the owner decided (ssos 10 instead of GBP's 5 for an unpaid order). Pure: it gets our payload
and what was read from GBP."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.services.tn_pedidos_sombra.builder import build
from app.services.tn_pedidos_sombra.comparison import GbpLine, GbpOrder, compare
from tests.services.tn_pedidos_sombra.conftest import NOW, make_context, make_line, make_order


def gbp_order(**over) -> GbpOrder:
    base = {
        "soh_id": 7001,
        "bra_id": 45,
        "cust_id": 77,
        "sm_id": 5,
        "st_id": 26,
        "ssos_id": 20,
        "total": Decimal("1210.00"),
        "discount": Decimal("0"),
        "created_at": NOW - timedelta(minutes=4),
        "lines": (GbpLine(item_id=10, qty=Decimal("1"), price=Decimal("1000.00")),),
    }
    base.update(over)
    return GbpOrder(**base)


def run(order=None, lines=None, gbp="default", ctx=None, now=NOW):
    order = order or make_order()
    result = build(order, [make_line()] if lines is None else lines, ctx or make_context())
    return compare(
        result.payload,
        gbp_order() if gbp == "default" else gbp,
        state=result.state,
        tn_created_at=order.tn_created_at,
        tn_paid_at=order.paid_at,
        now=now,
    )


def unexplained(comparison) -> list[str]:
    return [
        name
        for name, f in comparison.fields.items()
        if not f["equal"] and not f["expected"] and not f.get("informational")
    ]


class TestEqualOrders:
    def test_an_identical_order_is_a_match_and_every_field_shows_ours_and_gbps(self) -> None:
        comparison = run()

        assert comparison.status == "match"
        assert {name: (f["ours"], f["gbp"], f["equal"], f["expected"]) for name, f in comparison.fields.items()} == {
            "customer": (77, 77, True, False),
            "seller": (5, 5, True, False),
            "branch": (45, 45, True, False),
            "st_id": (26, 26, True, False),
            "ssos_id": (20, 20, True, False),
            "lines": (
                [{"item_id": 10, "qty": 1, "price": "1000.00"}],
                [{"item_id": 10, "qty": 1, "price": "1000.00"}],
                True,
                False,
            ),
            "shipping": (None, None, True, False),
            "payment_discount": (None, None, True, False),
            "total": ("1210.00", "1210.00", True, False),
            "discounts": (
                {"gateway": "0.00", "coupon": "0.00", "promotional": "0.00"},
                {"soh_discount": "0.00", "lines_without_item": []},
                None,
                False,
            ),
        }

    def test_the_discounts_are_shown_but_never_decide_the_status(self) -> None:
        discounts = run().fields["discounts"]

        assert discounts["informational"] is True


class TestDifferences:
    @pytest.mark.parametrize(
        ("gbp_over", "field"),
        [
            ({"cust_id": 78}, "customer"),
            ({"sm_id": 9}, "seller"),
            ({"bra_id": 1}, "branch"),
            ({"st_id": 19}, "st_id"),
            ({"ssos_id": 50}, "ssos_id"),
            ({"total": Decimal("1212.00")}, "total"),
        ],
    )
    def test_each_header_field_that_differs_is_a_diff_naming_it(self, gbp_over, field) -> None:
        comparison = run(gbp=gbp_order(**gbp_over))

        assert comparison.status == "diff"
        assert unexplained(comparison) == [field]

    def test_a_customer_we_would_create_is_a_diff_against_the_one_gbp_used(self) -> None:
        order = make_order(cliente_id=None, cliente_match_source="none")

        comparison = run(order)

        assert comparison.status == "diff"
        assert comparison.fields["customer"]["ours"] is None
        assert "customer" in unexplained(comparison)

    def test_the_total_tolerates_one_peso(self) -> None:
        assert run(gbp=gbp_order(total=Decimal("1211.00"))).status == "match"
        assert run(gbp=gbp_order(total=Decimal("1209.00"))).status == "match"
        assert run(gbp=gbp_order(total=Decimal("1211.01"))).status == "diff"


class TestExpectedArea:
    def test_ours_10_against_gbps_5_for_an_unpaid_order_is_expected_never_a_diff(self) -> None:
        order = make_order(payment_status="pending", paid_at=None)

        comparison = run(order, gbp=gbp_order(ssos_id=5, st_id=19))

        field = comparison.fields["ssos_id"]
        assert (field["ours"], field["gbp"], field["equal"], field["expected"]) == (10, 5, False, True)
        assert comparison.status == "match"

    def test_ours_10_against_any_other_gbp_state_is_a_diff(self) -> None:
        order = make_order(payment_status="pending", paid_at=None)

        comparison = run(order, gbp=gbp_order(ssos_id=20, st_id=19))

        assert unexplained(comparison) == ["ssos_id"]

    def test_ours_20_against_gbps_5_is_a_diff(self) -> None:
        assert unexplained(run(gbp=gbp_order(ssos_id=5))) == ["ssos_id"]


class TestLines:
    def line(self, item_id, qty, price) -> GbpLine:
        return GbpLine(item_id=item_id, qty=Decimal(qty), price=Decimal(price))

    def test_the_price_tolerates_one_peso_and_the_order_of_the_lines_does_not_matter(self) -> None:
        ctx = make_context(variant_links=make_context().variant_links | {12: make_context().variant_links[11]})
        lines = [
            make_line(line_id=1, variant_id=11, price="1210.00", qty=2),
            make_line(line_id=2, variant_id=12, price="605.00"),
        ]
        gbp = gbp_order(
            total=Decimal("3025.00"),
            lines=(self.line(10, 1, "500.99"), self.line(10, 2, "1000.00")),
        )

        comparison = run(make_order(total=Decimal("3025.00")), lines=lines, gbp=gbp, ctx=ctx)

        assert comparison.fields["lines"]["equal"] is True

    def test_a_price_more_than_one_peso_away_is_a_diff_with_both_sides_listed(self) -> None:
        comparison = run(gbp=gbp_order(lines=(self.line(10, 1, "998.99"),)))

        lines = comparison.fields["lines"]
        assert lines["equal"] is False and unexplained(comparison) == ["lines"]
        assert lines["unmatched_ours"] == [{"item_id": 10, "qty": 1, "price": "1000.00"}]
        assert lines["unmatched_gbp"] == [{"item_id": 10, "qty": 1, "price": "998.99"}]

    def test_a_different_quantity_or_item_is_a_diff(self) -> None:
        assert unexplained(run(gbp=gbp_order(lines=(self.line(10, 2, "1000.00"),)))) == ["lines"]
        assert unexplained(run(gbp=gbp_order(lines=(self.line(11, 1, "1000.00"),)))) == ["lines"]

    def test_an_extra_gbp_line_is_a_diff_and_a_line_without_item_is_reported_next_to_the_discounts(self) -> None:
        extra = GbpLine(item_id=None, qty=Decimal("1"), price=Decimal("-100.00"))
        comparison = run(gbp=gbp_order(lines=(self.line(10, 1, "1000.00"), extra)))

        assert unexplained(comparison) == ["lines"]
        assert comparison.fields["lines"]["unmatched_gbp"] == [{"item_id": None, "qty": 1, "price": "-100.00"}]
        assert comparison.fields["discounts"]["gbp"]["lines_without_item"] == [
            {"item_id": None, "qty": 1, "price": "-100.00"}
        ]


PRODUCT = GbpLine(10, Decimal("1"), Decimal("1000.00"))


class TestShipping:
    def ship(self) -> object:
        return make_order(
            shipping_pickup_type="ship", shipping_cost_customer=Decimal("1105.00"), total=Decimal("2315.00")
        )

    def test_the_shipping_line_2953_is_compared_apart_by_amount(self) -> None:
        gbp = gbp_order(total=Decimal("2315.00"), lines=(PRODUCT, GbpLine(2953, Decimal("1"), Decimal("1000.40"))))

        comparison = run(self.ship(), gbp=gbp)

        assert comparison.status == "match"
        assert comparison.fields["lines"]["equal"] is True
        shipping = comparison.fields["shipping"]
        assert (shipping["ours"], shipping["gbp"], shipping["equal"]) == ("1000.00", "1000.40", True)

    def test_gbp_without_the_shipping_line_is_a_diff(self) -> None:
        comparison = run(self.ship(), gbp=gbp_order(total=Decimal("2315.00")))

        assert unexplained(comparison) == ["shipping"]
        assert (comparison.fields["shipping"]["ours"], comparison.fields["shipping"]["gbp"]) == ("1000.00", None)

    def test_gbp_with_a_shipping_line_where_we_have_none_is_a_diff(self) -> None:
        gbp = gbp_order(lines=(PRODUCT, GbpLine(2953, Decimal("1"), Decimal("500.00"))))

        assert unexplained(run(gbp=gbp)) == ["shipping"]

    def test_a_shipping_amount_more_than_one_peso_away_is_a_diff(self) -> None:
        gbp = gbp_order(total=Decimal("2315.00"), lines=(PRODUCT, GbpLine(2953, Decimal("1"), Decimal("826.45"))))

        assert unexplained(run(self.ship(), gbp=gbp)) == ["shipping"]


class TestPaymentDiscount:
    def discounted(self) -> object:
        return make_order(discount_gateway=Decimal("121.00"), total=Decimal("1089.00"))

    def test_the_payment_discount_line_2954_is_compared_by_signed_amount(self) -> None:
        gbp = gbp_order(total=Decimal("1089.00"), lines=(PRODUCT, GbpLine(2954, Decimal("-1"), Decimal("100.00"))))

        comparison = run(self.discounted(), gbp=gbp)

        assert comparison.status == "match"
        discount = comparison.fields["payment_discount"]
        assert (discount["ours"], discount["gbp"], discount["equal"]) == ("-100.00", "-100.00", True)

    def test_gbp_without_the_payment_discount_line_is_a_diff(self) -> None:
        comparison = run(self.discounted(), gbp=gbp_order(total=Decimal("1089.00")))

        assert unexplained(comparison) == ["payment_discount"]

    def test_a_2954_line_is_never_read_as_shipping(self) -> None:
        gbp = gbp_order(total=Decimal("1089.00"), lines=(PRODUCT, GbpLine(2954, Decimal("-1"), Decimal("100.00"))))

        assert run(self.discounted(), gbp=gbp).fields["shipping"]["gbp"] is None


class TestNoGbpOrder:
    def test_before_30_minutes_it_is_pending(self) -> None:
        order = make_order(tn_created_at=NOW - timedelta(minutes=29, seconds=59))

        comparison = run(order, gbp=None)

        assert (comparison.status, comparison.fields) == ("pending", {})

    def test_from_30_minutes_it_is_gbp_missing(self) -> None:
        order = make_order(tn_created_at=NOW - timedelta(minutes=30))

        assert run(order, gbp=None).status == "gbp_missing"


class TestContext:
    def test_it_records_whether_the_order_was_paid_when_gbp_created_it(self) -> None:
        paid_before = run(
            make_order(paid_at=NOW - timedelta(minutes=10)), gbp=gbp_order(created_at=NOW - timedelta(minutes=4))
        )
        paid_after = run(
            make_order(paid_at=NOW - timedelta(minutes=1)), gbp=gbp_order(created_at=NOW - timedelta(minutes=4))
        )

        assert paid_before.context["paid_before_gbp_created"] is True
        assert paid_after.context["paid_before_gbp_created"] is False
        assert paid_after.context["gbp_created_at"] == (NOW - timedelta(minutes=4)).isoformat()

    def test_more_than_one_gbp_order_for_the_same_tn_order_is_a_diff(self) -> None:
        comparison = run(gbp=gbp_order(duplicates=2))

        assert unexplained(comparison) == ["gbp_orders"]


class TestReviewAndSkipped:
    def test_a_review_order_compares_only_the_header_fields(self) -> None:
        ctx = make_context(variant_links={})

        comparison = run(ctx=ctx)

        assert set(comparison.fields) == {"customer", "seller", "branch", "st_id", "ssos_id"}
        assert comparison.status == "match"

    def test_a_skipped_order_gbp_did_create_is_an_expected_difference_that_asks_for_a_cancel(self) -> None:
        comparison = run(make_order(status="cancelled"))

        field = comparison.fields["order"]
        assert (field["ours"], field["gbp"], field["equal"], field["expected"]) == ("not_created", 7001, False, True)
        assert comparison.status == "match"

    def test_a_skipped_order_gbp_did_not_create_either_is_a_match_once_the_wait_is_over(self) -> None:
        cancelled = make_order(status="cancelled", tn_created_at=NOW - timedelta(minutes=45))
        recent = make_order(status="cancelled", tn_created_at=NOW - timedelta(minutes=2))

        assert run(cancelled, gbp=None).status == "match"
        assert run(recent, gbp=None).status == "pending"
