"""One run of the shadow (tn-pedidos-sombra S1, S2, S3, S4, S5): builds the orders new or changed since the last build,
compares the rows not yet `match` with GBP's own order, and writes only `tn_order_gbp`. Invented data on the SQLite
`db`; GBP's tables are Pricing's own mirror of them, so nothing leaves the test."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.models.tn_order import TnOrder, TnOrderItem
from app.models.tn_order_gbp import TnOrderGbp
from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tn_pedidos_sombra import runner
from app.services.tn_pedidos_sombra.runner import run_shadow
from tests.services.tn_pedidos_sombra.conftest import (
    NOW,
    NUMBER,
    TN_ID,
    seed_catalog,
    seed_gbp_order,
    seed_order,
)


@pytest.fixture()
def catalog(db) -> None:
    seed_catalog(db)


def row(db, tn_order_id: int = TN_ID) -> TnOrderGbp:
    db.expire_all()
    return db.get(TnOrderGbp, tn_order_id)


class TestBuild:
    def test_a_new_order_gets_its_row_with_the_payload_and_waits_for_gbp(self, db, catalog) -> None:
        seed_order(db)

        summary = run_shadow(db, now=NOW)

        saved = row(db)
        assert (saved.state, saved.review_reasons, saved.target_ssos_id) == ("built", [], 20)
        assert saved.payment_kind == "mp_credit_card"
        assert saved.payload["internal_annotation"] == f"Orden: {NUMBER}  ({TN_ID})"
        assert saved.tn_updated_at_seen == db.get(TnOrder, TN_ID).tn_updated_at
        assert saved.built_at is not None
        assert (saved.comparison_status, saved.gbp_soh_id, saved.gbp_bra_id) == ("pending", None, None)
        assert (saved.would_actions, saved.error) == ([], None)
        assert (summary.built, summary.compared) == (1, 1)

    def test_the_customer_the_seller_and_the_items_come_from_pricing_s_tables(self, db, catalog) -> None:
        seed_order(db, lines=((1, 11, "1210.00", 2), (2, 21, "1105.00", 1)))

        run_shadow(db, now=NOW)

        payload = row(db).payload
        assert (payload["cust_id"], payload["sm_id"]) == (77, 5)
        assert [(line["item_id"], line["price"]) for line in payload["lines"]] == [(10, "1000.00"), (20, "1000.00")]

    def test_an_order_with_a_doubtful_link_is_review_with_its_reason(self, db, catalog) -> None:
        seed_order(db, lines=((1, 31, "1210.00", 1),))

        run_shadow(db, now=NOW)

        saved = row(db)
        assert (saved.state, saved.review_reasons) == ("review", ["item_link_duda"])

    def test_a_second_run_changes_nothing_and_a_changed_order_is_built_again(self, db, catalog) -> None:
        order = seed_order(db)
        run_shadow(db, now=NOW)
        first = row(db)
        built_at, payload = first.built_at, first.payload

        again = run_shadow(db, now=NOW + timedelta(minutes=1))
        assert again.built == 0
        assert (row(db).built_at, row(db).payload) == (built_at, payload)

        order.tn_updated_at = NOW
        order.shipping_pickup_type = "ship"
        order.shipping_cost_customer = Decimal("1105.00")
        db.flush()
        changed = run_shadow(db, now=NOW + timedelta(minutes=2))

        assert changed.built == 1
        saved = row(db)
        assert saved.tn_updated_at_seen.replace(tzinfo=None) == NOW.replace(tzinfo=None)
        assert saved.built_at > built_at
        assert saved.payload["lines"][-1] | {"kind": "shipping", "price": "1000.00"} == saved.payload["lines"][-1]

    def test_a_batch_is_bounded_and_the_newest_orders_go_first(self, db, catalog) -> None:
        for offset in range(3):
            seed_order(db, TN_ID + offset, number=NUMBER + offset, tn_updated_at=NOW - timedelta(hours=3 - offset))

        summary = run_shadow(db, now=NOW, limit=2)

        assert summary.built == 2
        assert {saved.tn_order_id for saved in db.query(TnOrderGbp).all()} == {TN_ID + 1, TN_ID + 2}
        run_shadow(db, now=NOW, limit=2)
        assert db.query(TnOrderGbp).count() == 3

    def test_only_orders_created_from_october_1st_argentina_are_built(self, db, catalog) -> None:
        # Owner (21/12): "al pricing trae desde 01/10". 2026-10-01 00:00 in Argentina is 03:00 UTC.
        start = datetime(2026, 10, 1, 3, 0, tzinfo=UTC)
        seed_order(db, TN_ID, number=NUMBER, tn_created_at=start - timedelta(seconds=1), tn_updated_at=NOW)
        seed_order(db, TN_ID + 1, number=NUMBER + 1, tn_created_at=start, tn_updated_at=NOW)
        seed_order(db, TN_ID + 2, number=NUMBER + 2, tn_created_at=None, tn_updated_at=start - timedelta(days=1))
        seed_order(db, TN_ID + 3, number=NUMBER + 3, tn_created_at=None, tn_updated_at=start)

        summary = run_shadow(db, now=NOW)

        assert summary.built == 2
        assert {saved.tn_order_id for saved in db.query(TnOrderGbp).all()} == {TN_ID + 1, TN_ID + 3}
        assert run_shadow(db, now=NOW).built == 0

    def test_a_failure_building_one_order_marks_it_review_and_the_rest_go_on(self, db, catalog, monkeypatch) -> None:
        seed_order(db, TN_ID, tn_updated_at=NOW - timedelta(hours=1))
        seed_order(db, TN_ID + 1, number=NUMBER + 1)
        real = runner.build

        def flaky(order, lines, ctx):
            if order.tn_order_id == TN_ID + 1:
                raise ValueError("secret@example.com")
            return real(order, lines, ctx)

        monkeypatch.setattr(runner, "build", flaky)

        summary = run_shadow(db, now=NOW)

        broken = row(db, TN_ID + 1)
        assert (broken.state, broken.review_reasons, broken.error) == ("review", ["build_error"], "ValueError")
        assert row(db, TN_ID).state == "built"
        assert summary.errors == 1


class TestCompare:
    def test_gbps_order_is_found_by_user_50021_and_the_tn_id_in_the_annotation(self, db, catalog) -> None:
        seed_order(db)
        seed_gbp_order(db)

        run_shadow(db, now=NOW)

        saved = row(db)
        assert (saved.comparison_status, saved.gbp_soh_id, saved.gbp_bra_id) == ("match", 7001, 45)
        assert saved.compared_at is not None
        assert saved.comparison["fields"]["customer"] == {"ours": 77, "gbp": 77, "equal": True, "expected": False}

    def test_the_order_of_another_user_or_with_the_number_instead_of_the_id_is_not_gbps_module_order(
        self, db, catalog
    ) -> None:
        seed_order(db)
        seed_gbp_order(db, soh_id=7002, user_id=1)  # a person's order with the same annotation
        seed_gbp_order(db, soh_id=7003, tn_order_id=NUMBER)  # annotation (1001): another TN order's id

        run_shadow(db, now=NOW)

        assert (row(db).comparison_status, row(db).gbp_soh_id) == ("pending", None)

    def test_a_difference_is_a_diff_with_the_field_that_differs(self, db, catalog) -> None:
        seed_order(db)
        seed_gbp_order(db, sm_id=9)

        run_shadow(db, now=NOW)

        saved = row(db)
        assert saved.comparison_status == "diff"
        assert saved.comparison["fields"]["seller"] == {"ours": 5, "gbp": 9, "equal": False, "expected": False}

    def test_an_unpaid_order_in_10_against_gbps_5_is_a_match_with_the_expected_flag(self, db, catalog) -> None:
        seed_order(db, payment_status="pending", paid_at=None)
        seed_gbp_order(db, ssos_id=5, st_id=19)

        run_shadow(db, now=NOW)

        saved = row(db)
        assert (saved.comparison_status, saved.target_ssos_id) == ("match", 10)
        assert saved.comparison["fields"]["ssos_id"]["expected"] is True

    def test_without_gbps_order_it_is_missing_after_30_minutes_and_pending_before(self, db, catalog) -> None:
        seed_order(db, TN_ID, tn_created_at=NOW - timedelta(minutes=31))
        seed_order(db, TN_ID + 1, number=NUMBER + 1, tn_created_at=NOW - timedelta(minutes=10))

        run_shadow(db, now=NOW)

        assert row(db, TN_ID).comparison_status == "gbp_missing"
        assert row(db, TN_ID + 1).comparison_status == "pending"

    def test_a_row_not_yet_match_is_compared_again_without_building_it_again(self, db, catalog) -> None:
        seed_order(db)
        run_shadow(db, now=NOW)
        built_at = row(db).built_at
        seed_gbp_order(db)

        summary = run_shadow(db, now=NOW + timedelta(minutes=10))

        saved = row(db)
        assert (summary.built, summary.compared) == (0, 1)
        assert (saved.comparison_status, saved.gbp_soh_id, saved.built_at) == ("match", 7001, built_at)

    def test_a_match_is_not_compared_again(self, db, catalog) -> None:
        seed_order(db)
        seed_gbp_order(db)
        run_shadow(db, now=NOW)
        compared_at = row(db).compared_at

        summary = run_shadow(db, now=NOW + timedelta(minutes=10))

        assert summary.compared == 0
        assert row(db).compared_at == compared_at


class TestWouldActions:
    def test_a_later_payment_adds_the_move_from_10_to_20(self, db, catalog) -> None:
        order = seed_order(db, payment_status="pending", paid_at=None)
        seed_gbp_order(db, ssos_id=5, st_id=19)
        run_shadow(db, now=NOW)
        assert row(db).would_actions == []

        order.payment_status = "paid"
        order.paid_at = NOW
        order.tn_updated_at = NOW
        db.flush()
        run_shadow(db, now=NOW + timedelta(minutes=10))

        saved = row(db)
        assert saved.target_ssos_id == 20
        assert saved.would_actions == [{"action": "move_ssos_10_to_20"}]

    def test_the_move_is_kept_when_the_order_is_built_again(self, db, catalog) -> None:
        order = seed_order(db, payment_status="pending", paid_at=None)
        run_shadow(db, now=NOW)
        order.payment_status = "paid"
        order.tn_updated_at = NOW
        db.flush()
        run_shadow(db, now=NOW + timedelta(minutes=10))
        order.tn_updated_at = NOW + timedelta(minutes=20)
        db.flush()

        run_shadow(db, now=NOW + timedelta(minutes=30))

        assert row(db).would_actions == [{"action": "move_ssos_10_to_20"}]

    @pytest.mark.parametrize(
        ("order_over"), [{"status": "cancelled"}, {"payment_status": "voided"}], ids=["cancelled", "voided"]
    )
    def test_a_cancelled_or_voided_order_gbp_created_in_pending_web_would_be_cancelled_with_gbps_state(
        self, db, catalog, order_over
    ) -> None:
        seed_order(db, **order_over)
        seed_gbp_order(db, ssos_id=5)

        run_shadow(db, now=NOW)

        saved = row(db)
        assert (saved.state, saved.target_ssos_id, saved.payload) == ("skipped", None, None)
        assert saved.would_actions == [
            {
                "action": "cancel",
                "gbp_ssos_id": 5,
                "method": "to_confirm_with_gbp",
            }
        ]
        assert (saved.comparison_status, saved.gbp_soh_id) == ("match", 7001)

    @pytest.mark.parametrize("gbp_ssos", [20, 50])
    def test_an_order_already_in_20_or_50_is_cancelled_by_hand(self, db, catalog, gbp_ssos) -> None:
        seed_order(db, status="cancelled")
        seed_gbp_order(db, ssos_id=gbp_ssos)

        run_shadow(db, now=NOW)

        assert row(db).would_actions == [{"action": "cancel_manual", "gbp_ssos_id": gbp_ssos}]

    def test_a_cancelled_order_without_a_gbp_order_has_nothing_to_cancel(self, db, catalog) -> None:
        seed_order(db, status="cancelled", tn_created_at=NOW - timedelta(hours=1))

        run_shadow(db, now=NOW)

        saved = row(db)
        assert (saved.would_actions, saved.comparison_status) == ([], "match")


class TestOnlyWritesItsOwnTable:
    def test_nothing_else_changes(self, db, catalog) -> None:
        seed_order(db, TN_ID, status="cancelled")
        seed_order(db, TN_ID + 1, number=NUMBER + 1)
        seed_gbp_order(db, TN_ID, soh_id=7001, ssos_id=5)
        seed_gbp_order(db, TN_ID + 1, soh_id=7002, number=NUMBER + 1)

        def snapshot():
            db.expire_all()
            return {
                model.__tablename__: sorted(
                    tuple(sorted((c.key, repr(getattr(r, c.key))) for c in model.__mapper__.column_attrs))
                    for r in db.query(model).all()
                )
                for model in (TnOrder, TnOrderItem, TnVinculoVariante, SaleOrderHeader, SaleOrderDetail)
            }

        before = snapshot()
        run_shadow(db, now=NOW)
        run_shadow(db, now=NOW + timedelta(minutes=10))

        assert snapshot() == before
        assert db.query(TnOrderGbp).count() == 2
