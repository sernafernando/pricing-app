"""auditoria-pcs B: the PCs' parts without a catalog row, with their stock and cost. Real Postgres, invented data."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.stock_por_deposito import StockPorDeposito
from app.services.combos.pc_bases import PARTS, STOCK_MAX_AGE, PcBase, pc_bases
from app.services.erp_stock import STOCK_SENTINEL
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import combo, product
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401

pytestmark = pytest.mark.postgres

NOW = datetime.now(timezone.utc)
READ_AT = NOW - STOCK_MAX_AGE + timedelta(hours=1)
TOO_OLD = NOW - STOCK_MAX_AGE - timedelta(hours=1)
PC, OTHER_PC, KIT, MEMORY = 1, 2, 3, 10  # they have a catalog row
BASE, NO_STOCK_ROW, UNLIMITED, NO_COST, KIT_PART, OLD = 20, 21, 22, 23, 24, 25  # they do not


def _erp_only(
    conn, item: int, cost: float | None = None, stocks: dict[int, int] | None = None, read_at: datetime = READ_AT
) -> None:
    conn.execute(
        text("INSERT INTO tb_item (comp_id, item_id, item_code, item_desc, cat_id) VALUES (1, :i, :c, :d, 72)"),
        {"i": item, "c": f"BASE{item}", "d": f"Base {item}"},
    )
    if cost is not None:
        conn.execute(
            text(
                "INSERT INTO tb_item_cost_list (comp_id, coslis_id, item_id, coslis_price, curr_id) VALUES (1,1,:i,:p,2)"
            ),
            {"i": item, "p": cost},
        )
    for depot, stock in (stocks or {}).items():
        conn.execute(
            text("INSERT INTO stock_por_deposito (item_id, stor_id, stock, updated_at) VALUES (:i, :d, :s, :at)"),
            {"i": item, "d": depot, "s": stock, "at": read_at},
        )


def _fill(conn) -> None:
    StockPorDeposito.__table__.create(conn, checkfirst=True)
    conn.execute(text("DELETE FROM stock_por_deposito"))
    product(conn, PC, 500, "USD", 3, 47)
    product(conn, OTHER_PC, 600, "USD", 3, 47)
    product(conn, KIT, 50, "USD", 0, 57)
    product(conn, MEMORY, 40, "USD", 9, 60)
    _erp_only(conn, BASE, 61.5, {1: 3, 22: 2})
    _erp_only(conn, NO_STOCK_ROW, 10)
    _erp_only(conn, UNLIMITED, 10, {1: STOCK_SENTINEL})
    _erp_only(conn, NO_COST, None, {1: 4})
    _erp_only(conn, KIT_PART, 10, {1: 5})
    _erp_only(conn, OLD, 10, {1: 5}, TOO_OLD)
    conn.execute(text("INSERT INTO tb_brand (comp_id, brand_id, brand_desc) VALUES (1, 9, 'Demo')"))
    conn.execute(text("UPDATE tb_item SET brand_id = 9 WHERE item_id = :i"), {"i": BASE})
    combo(conn, PC, (BASE, 1), (MEMORY, 2), (NO_STOCK_ROW, 1), (UNLIMITED, 1), (NO_COST, 1), (OLD, 1))
    combo(conn, OTHER_PC, (BASE, 1), (MEMORY, 1))
    combo(conn, KIT, (KIT_PART, 1), (MEMORY, 1))


@pytest.fixture()
def found(pg) -> dict[int, PcBase]:
    seed_rows(pg, _fill)
    with Session(pg) as session:
        bases = pc_bases(session)
    assert len(bases) == len({b.item_id for b in bases})
    return {b.item_id: b for b in bases}


def test_a_base_shared_by_two_pcs_comes_once_with_depot_1s_stock_and_its_list_cost(found) -> None:
    assert found[BASE] == PcBase(BASE, "BASE20", "Base 20", "Demo", 3, None, None, Decimal("61.5"), "USD")


def test_a_part_with_a_catalog_row_and_a_part_of_another_combo_are_not_bases(found) -> None:
    assert found.keys() == {BASE, NO_STOCK_ROW, UNLIMITED, NO_COST, OLD}


def test_an_unknown_stock_or_cost_is_never_zero(found) -> None:
    assert found[NO_STOCK_ROW].stock is None and found[UNLIMITED].stock is None
    assert (found[NO_STOCK_ROW].unlimited_stock, found[UNLIMITED].unlimited_stock) == (None, STOCK_SENTINEL)
    assert found[NO_COST].stock == 4 and found[NO_COST].costo is None


def test_a_stock_read_too_long_ago_is_unknown_and_says_when(found) -> None:
    assert (found[OLD].stock, found[OLD].stale_stock_at) == (None, TOO_OLD)
    assert found[NO_STOCK_ROW].stale_stock_at is None


def test_only_the_ones_that_pass_the_conditions(pg, found) -> None:
    with Session(pg) as session:
        assert [b.item_id for b in pc_bases(session, PARTS.c.marca == "Demo")] == [BASE]
