"""tn-ventas-directo PR 1: TN orders from the API land in `tn_orders` and its child tables with everything TN gives
(payment method, installments, coupons, shipping), only when the payload is newer, with one history event per change,
and each line mapped to our product without reading any ERP table."""

# ruff: noqa: F811 -- the fixture is imported and used by name

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.tn_orders_ingestion import latest_tn_updated_at, parse_ts, upsert_orders
from tests.services.tn_orders_pg import erp, tn_order, tn_orders_pg, tn_variant  # noqa: F401

pytestmark = pytest.mark.postgres


def _upsert(engine, orders: list[dict], source: str = "poll") -> dict[str, int]:
    with Session(engine) as db:
        counters = upsert_orders(db, orders, source=source)
        db.commit()
    return counters


def _one(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).mappings().one()


def _all(engine, sql: str, **params) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def test_tn_timestamps_parse_with_both_offset_shapes() -> None:
    assert parse_ts("2026-11-29T14:03:44+0000") == datetime(2026, 11, 29, 14, 3, 44, tzinfo=UTC)
    assert parse_ts("2026-11-30T13:23:22+00:00") == datetime(2026, 11, 30, 13, 23, 22, tzinfo=UTC)
    assert parse_ts(None) is None and parse_ts("nope") is None


def test_tn_timestamps_with_fractional_seconds_or_z_parse_and_naive_ones_are_utc() -> None:
    assert parse_ts("2026-11-29T14:03:44.123+0000") == datetime(2026, 11, 29, 14, 3, 44, 123000, tzinfo=UTC)
    assert parse_ts("2026-11-29T14:03:44Z") == datetime(2026, 11, 29, 14, 3, 44, tzinfo=UTC)
    assert parse_ts("2026-11-29T14:03:44") == datetime(2026, 11, 29, 14, 3, 44, tzinfo=UTC)


def test_an_order_with_an_unparseable_updated_at_is_counted_and_warned_never_dropped_silently(
    tn_orders_pg, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.services.tn_orders_ingestion"):
        counters = _upsert(tn_orders_pg, [tn_order(updated_at="ayer a la tarde"), tn_order(id=900002, number=502)])

    assert counters["sin_fecha"] == 1 and counters["nuevas"] == 1
    assert "900001" in caplog.text
    assert [r["tn_order_id"] for r in _all(tn_orders_pg, "SELECT tn_order_id FROM tn_orders")] == [900002]


def test_a_new_order_stores_payment_shipping_coupons_lines_fulfillments_and_a_first_event(tn_orders_pg) -> None:
    counters = _upsert(tn_orders_pg, [tn_order()], source="backfill")

    assert counters == {
        "recibidas": 1,
        "nuevas": 1,
        "actualizadas": 0,
        "sin_cambios": 0,
        "sin_fecha": 0,
        "lineas_sin_producto": 2,
    }
    order = _one(tn_orders_pg, "SELECT * FROM tn_orders WHERE tn_order_id = 900001")
    assert order["number"] == 501
    assert (order["status"], order["payment_status"], order["shipping_status"]) == ("open", "pending", "unpacked")
    assert (order["gateway"], order["gateway_payment_id"]) == ("mercado-pago", "77001")
    assert (order["payment_method"], order["card_company"], order["installments"]) == ("credit_card", "visa", 3)
    assert order["discount_coupon"] == Decimal("50.00") and order["promotional_discount"] == Decimal("10.00")
    assert order["coupon_codes"] == ["INVENTADO10"]
    assert (order["shipping_cost_customer"], order["shipping_cost_owner"]) == (Decimal("200.00"), Decimal("250.00"))
    assert order["customer_id"] == 3001 and order["storefront"] == "web"
    assert order["tn_updated_at"] == datetime(2026, 11, 29, 14, 3, 45, tzinfo=UTC)
    assert order["raw"]["gateway_name"] == "Mercado Pago"
    lines = _all(tn_orders_pg, "SELECT tn_line_id, quantity, price FROM tn_order_items ORDER BY tn_line_id")
    assert lines == [
        {"tn_line_id": 11, "quantity": 1, "price": Decimal("500.00")},
        {"tn_line_id": 12, "quantity": 2, "price": Decimal("250.00")},
    ]
    fulfillment = _one(tn_orders_pg, "SELECT * FROM tn_order_fulfillments")
    assert (fulfillment["fulfillment_id"], fulfillment["status"], fulfillment["location_name"]) == (
        "FUL1",
        "UNPACKED",
        "Depósito",
    )
    event = _one(tn_orders_pg, "SELECT * FROM tn_order_events")
    assert (event["source"], event["status_old"], event["payment_status_new"], event["diff"]) == (
        "backfill",
        None,
        "pending",
        None,
    )


def test_the_same_or_an_older_payload_changes_nothing(tn_orders_pg) -> None:
    _upsert(tn_orders_pg, [tn_order()])

    again = _upsert(tn_orders_pg, [tn_order()])
    older = _upsert(tn_orders_pg, [tn_order(updated_at="2026-11-29T10:00:00+0000", payment_status="paid")])

    assert again["sin_cambios"] == 1 and older["sin_cambios"] == 1
    assert _one(tn_orders_pg, "SELECT payment_status FROM tn_orders")["payment_status"] == "pending"
    assert _one(tn_orders_pg, "SELECT COUNT(*) AS n FROM tn_order_events")["n"] == 1


def test_a_newer_payload_updates_the_order_and_appends_an_event_with_the_changes(tn_orders_pg) -> None:
    _upsert(tn_orders_pg, [tn_order()])

    counters = _upsert(
        tn_orders_pg,
        [
            tn_order(
                updated_at="2026-11-30T09:00:00+0000",
                payment_status="paid",
                paid_at="2026-11-30T08:59:00+0000",
                total_paid="1140.00",
                fulfillments=[],
            )
        ],
    )

    assert counters["actualizadas"] == 1
    order = _one(tn_orders_pg, "SELECT payment_status, paid_at, total_paid FROM tn_orders")
    assert order["payment_status"] == "paid"
    assert order["paid_at"] == datetime(2026, 11, 30, 8, 59, tzinfo=UTC)
    assert _one(tn_orders_pg, "SELECT COUNT(*) AS n FROM tn_order_fulfillments")["n"] == 0
    event = _all(tn_orders_pg, "SELECT * FROM tn_order_events ORDER BY id")[-1]
    assert (event["payment_status_old"], event["payment_status_new"]) == ("pending", "paid")
    assert event["diff"]["payment_status"] == {"old": "pending", "new": "paid"}
    assert event["diff"]["fulfillments"] == {"changed": True}
    assert "updated_at" not in event["diff"]


def test_a_cancelled_order_keeps_its_reason_and_date(tn_orders_pg) -> None:
    _upsert(
        tn_orders_pg,
        [tn_order(status="cancelled", cancelled_at="2026-11-29T15:00:00+0000", cancel_reason="customer")],
    )

    order = _one(tn_orders_pg, "SELECT status, cancelled_at, cancel_reason FROM tn_orders")
    assert order["status"] == "cancelled" and order["cancel_reason"] == "customer"
    assert order["cancelled_at"] == datetime(2026, 11, 29, 15, tzinfo=UTC)


def test_within_one_batch_the_newest_payload_of_an_order_wins(tn_orders_pg) -> None:
    counters = _upsert(
        tn_orders_pg,
        [tn_order(updated_at="2026-11-30T09:00:00+0000", status="closed"), tn_order()],
    )

    assert counters["nuevas"] == 1
    assert _one(tn_orders_pg, "SELECT status FROM tn_orders")["status"] == "closed"


def test_lines_map_by_tn_variant_then_by_sku_with_or_without_leading_zero_else_none(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        tn_variant(conn, 100, 1000, item_id=41)
        erp(conn, 42, "7790002")
    third = {"id": 13, "product_id": 300, "variant_id": 3000, "sku": "SINMATCH", "price": "1.00", "quantity": 1}
    fourth = {"id": 14, "product_id": 400, "variant_id": 4000, "sku": "7790004", "price": "1.00", "quantity": 1}
    with tn_orders_pg.begin() as conn:
        erp(conn, 44, "07790004")

    counters = _upsert(tn_orders_pg, [tn_order(products=[*tn_order()["products"], third, fourth])])

    lines = _all(tn_orders_pg, "SELECT tn_line_id, item_id, match_source FROM tn_order_items ORDER BY tn_line_id")
    assert lines == [
        {"tn_line_id": 11, "item_id": 41, "match_source": "variante"},
        {"tn_line_id": 12, "item_id": 42, "match_source": "sku"},
        {"tn_line_id": 13, "item_id": None, "match_source": "none"},
        {"tn_line_id": 14, "item_id": 44, "match_source": "sku"},
    ]
    assert counters["lineas_sin_producto"] == 1


def test_a_line_keeps_the_product_it_had_when_the_tn_variant_is_relinked_later(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        tn_variant(conn, 100, 1000, item_id=41)
    _upsert(tn_orders_pg, [tn_order()])
    with tn_orders_pg.begin() as conn:
        conn.execute(text("UPDATE tienda_nube_productos SET item_id = 99 WHERE variant_id = 1000"))
        erp(conn, 42, "7790002")

    _upsert(tn_orders_pg, [tn_order(updated_at="2026-11-30T09:00:00+0000")])

    lines = _all(tn_orders_pg, "SELECT tn_line_id, item_id, match_source FROM tn_order_items ORDER BY tn_line_id")
    assert lines == [
        {"tn_line_id": 11, "item_id": 41, "match_source": "variante"},
        {"tn_line_id": 12, "item_id": 42, "match_source": "sku"},
    ]


def test_a_line_removed_from_the_order_on_tn_is_removed_here(tn_orders_pg) -> None:
    _upsert(tn_orders_pg, [tn_order()])

    _upsert(tn_orders_pg, [tn_order(updated_at="2026-11-30T09:00:00+0000", products=tn_order()["products"][:1])])

    assert [r["tn_line_id"] for r in _all(tn_orders_pg, "SELECT tn_line_id FROM tn_order_items")] == [11]


def test_the_poll_cursor_is_the_newest_stored_tn_update(tn_orders_pg) -> None:
    with Session(tn_orders_pg) as db:
        assert latest_tn_updated_at(db) is None
    _upsert(tn_orders_pg, [tn_order(), tn_order(id=900002, number=502, updated_at="2026-11-30T01:00:00+0000")])

    with Session(tn_orders_pg) as db:
        assert latest_tn_updated_at(db) == datetime(2026, 11, 30, 1, tzinfo=UTC)


def test_a_bare_updated_at_bump_moves_the_cursor_but_appends_no_event(tn_orders_pg) -> None:
    _upsert(tn_orders_pg, [tn_order()])

    counters = _upsert(tn_orders_pg, [tn_order(updated_at="2026-11-30T09:00:00+0000")])

    assert counters["actualizadas"] == 1
    assert _one(tn_orders_pg, "SELECT tn_updated_at FROM tn_orders")["tn_updated_at"] == datetime(
        2026, 11, 30, 9, tzinfo=UTC
    )
    assert _one(tn_orders_pg, "SELECT COUNT(*) AS n FROM tn_order_events")["n"] == 1


def test_changed_personal_data_is_recorded_as_changed_without_its_values(tn_orders_pg) -> None:
    _upsert(tn_orders_pg, [tn_order(billing_phone="1111", contact_phone="2222", shipping_address={"street": "A"})])

    _upsert(
        tn_orders_pg,
        [
            tn_order(
                updated_at="2026-11-30T09:00:00+0000",
                contact_email="otro@example.invalid",
                contact_phone="3333",
                contact_identification="99999999",
                contact_name="Otro Nombre",
                billing_phone="4444",
                billing_address="Calle Inventada 1",
                shipping_address={"street": "B"},
                customer={"id": 3001, "email": "otro@example.invalid"},
                status="closed",
            )
        ],
    )

    diff = _all(tn_orders_pg, "SELECT diff FROM tn_order_events ORDER BY id")[-1]["diff"]
    for key in (
        "contact_email",
        "contact_phone",
        "contact_identification",
        "contact_name",
        "billing_phone",
        "billing_address",
        "shipping_address",
        "customer",
    ):
        assert diff[key] == {"changed": True}, key
    assert diff["status"] == {"old": "open", "new": "closed"}
    for value in ("otro@example.invalid", "3333", "99999999", "Otro Nombre", "4444", "Calle Inventada 1", "2222"):
        assert value not in str(diff), value
