"""The coupon figures per channel (owner 30/12: "No entiendo porque está la card de cupones en ventas por fuera...").

Coupons are Mercado Libre's only: canal=ml and canal=todo carry them on the KPIs, the rows and the CSV; canal=fuera
carries none, reads no coupon campaign, and a coupon sort saved from ML answers 200 there, never an error.
"""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

import csv
import io
from datetime import date

import pytest
from sqlalchemy import text

from app.services.ml_daily_metrics import board
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    MONITOR,
    URL,
    _doc,
    _env,
    _get,
    _ml_sale,
    _monitor,
    _products,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres

CSV_COLUMNS = ["Total Gauss c/ SO y cupones", "Markup c/ SO y cupones %"]
COUPON_SORTS = ("total_gauss_cupones", "markup_cupones")


@pytest.fixture()
def reads(monkeypatch) -> list:
    """The periods the board asks the coupon campaigns for; no sale here has an aporte."""
    calls = []

    def fake(db, desde, hasta):
        calls.append((desde, hasta))
        return {}

    monkeypatch.setattr(board, "line_aportes", fake)
    return calls


@pytest.fixture()
def sales(db, reads) -> None:
    """The same product sold in ML (tg 30 over 100) and por fuera (tg 148 over costo D 852)."""
    _products(db)
    _ml_sale(db, MONITOR, "MLA9001", date(2026, 9, 5), gross="200", tg="30", costo="100")
    # The ML sale paid a seller coupon of 7 that nobody covers.
    order_id = db.execute(text("SELECT order_id FROM ml_orders_ops")).scalar_one()
    db.execute(
        text(
            "INSERT INTO ml_payments_ops (payment_id, order_id, status) VALUES (770001, :o, 'approved');"
            "INSERT INTO ml_payment_charges (payment_id, name, type, amount, refunded) "
            "VALUES (770001, 'coupon_fee', 'coupon', 7, 0)"
        ),
        {"o": order_id},
    )
    _doc(db, date(2026, 9, 10), "1210", [_monitor("1000", "800")])


def _header(client, canal: str, **params) -> list:
    resp = client.get(f"{URL}/export", params={"canal": canal, **params})
    assert resp.status_code == 200, resp.text
    header, *lines = csv.reader(io.StringIO(resp.text.lstrip("\ufeff")), delimiter=";")
    assert lines and all(len(line) == len(header) for line in lines)
    return header


@pytest.mark.parametrize(("canal", "total"), [("ml", 30.0), ("todo", 178.0)])
def test_ml_and_todo_carry_the_coupon_figures(client, sales, reads, canal, total) -> None:
    body = _get(client, canal=canal)

    assert body["kpis"]["cupones"]["total_gauss"] == total
    assert (body["kpis"]["cupones"]["cupon_costo"], body["kpis"]["cupones"]["a_cargo_nuestro"]) == (7.0, 7.0)
    assert [row["cupones"]["total_gauss"] for row in body["rows"]] == [total]
    assert [name for name in _header(client, canal) if "cupones" in name] == CSV_COLUMNS
    assert reads


def test_fuera_carries_none_and_reads_no_coupon(client, sales, reads) -> None:
    body = _get(client, canal="fuera")

    assert body["kpis"]["total_gauss"]["value"] == 148.0  # the profit view is there, only the coupons are not
    assert body["kpis"]["cupones"] is None
    assert [row["cupones"] for row in body["rows"]] == [None]
    nodes = _get(client, canal="fuera", group_by="group", dimension="marca")["rows"]
    assert [node["cupones"] for node in nodes] == [None]
    header = _header(client, "fuera")
    assert "Total Gauss c/ SO" in header and not [name for name in header if "cupones" in name]
    assert reads == []


@pytest.mark.parametrize("sort", COUPON_SORTS)
def test_a_saved_coupon_sort_is_no_error_on_fuera(client, sales, sort) -> None:
    assert [row["product_item_id"] for row in _get(client, canal="fuera", sort=sort)["rows"]] == [MONITOR]
    assert _header(client, "fuera", sort=sort)
