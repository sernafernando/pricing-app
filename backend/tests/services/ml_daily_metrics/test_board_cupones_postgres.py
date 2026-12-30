# ruff: noqa: F811 -- the imported `catalog` fixture is requested by name
"""ml-coupon-campaigns S4/S5b on real Postgres: the total and the markup with sell out and coupons on the board.

Owner (30/12): "tenemos que tener el total con sell out - cupones en cupones": they start from the board's big Total
Gauss (with sell out where one applies) and add the aportes; before, they left the sell out out.

Owner (S5b, corrected 2026-12-11): Total Gauss already has the seller-funded coupon taken off ("hoy ya los restamos
los cupones en cada operación, el problema es los cupones que nos pagan y esos hay que sumarlos"), so the
total = Total Gauss + sell out + the coupon campaigns' aportes, and its markup comes from it. The aportes are income:
they ADD. Each sold line takes its share from `line_aportes` (tested in
`tests/services/test_ml_coupon_campaigns_line_aportes.py`); here it is replaced by fixed shares per (order, MLA).

Reuses the sell out catalog (`test_board_sell_in_out_postgres.catalog`): 31 (MLA931, two sales tg10/c50), 32
(MLA932, TP store, two sales tg20/c100), 33 (tg10/c50), 34 (cost 0), 35 (Total Gauss not resolved).
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.models.ml_sale_line import MlSaleLine
from app.services.ml_daily_metrics import board
from app.services.ml_daily_metrics.kpi_strip import CuponesFigures, cupones_of, delta_pct, kpi_cupones_of
from app.services.ml_daily_metrics.sales import sale_lines
from app.services.order_metrics.sale_lines_store import STORED_COLUMNS
from tests.services.ml_daily_metrics.test_board_postgres import _group, _order
from tests.services.ml_daily_metrics.test_board_sell_in_out_postgres import (  # noqa: F401 -- fixtures
    NOW,
    OFF,
    ON,
    TP_STORES,
    _env,
    _rows,
    catalog,
)

# Métricas ML's profit view: sell out and the coupon campaigns (the router sets both, `_margin_gate`).
CUP = dataclasses.replace(ON, cupones=True)
ORDER = 2000012345679000
APORTES = {
    (ORDER + 1, "MLA931"): Decimal("6"),
    (ORDER + 3, "MLA932"): Decimal("4"),
    # A line whose Total Gauss is not resolved yet takes nothing (its profit is not counted either).
    (ORDER + 7, "MLA935"): Decimal("9"),
}


@pytest.fixture()
def aportes(monkeypatch):
    calls = []

    def fake(db, desde, hasta):
        calls.append((desde, hasta))
        return dict(APORTES)

    monkeypatch.setattr(board, "line_aportes", fake)
    return calls


def _d(value: str) -> Decimal:
    return Decimal(value)


@pytest.mark.postgres
class TestBoardCupones:
    def test_off_reports_no_coupon_figure(self, catalog, aportes) -> None:
        row = _rows(catalog, OFF)["31"]

        assert (row.cupon_aportes, row.total_gauss_cupones, row.markup_cupones) == (None, None, None)
        assert aportes == []

    def test_sell_out_alone_reads_no_coupon_figure(self, catalog, aportes) -> None:
        # Publicaciones ML shares the board with `sell_in_out` only: it never pays for the coupon reads.
        row = _rows(catalog, ON)["31"]

        assert (row.cupon_aportes, row.total_gauss_cupones, row.markup_cupones) == (None, None, None)
        assert aportes == []

    def test_the_aportes_are_read_for_the_period(self, catalog, aportes) -> None:
        _rows(catalog, CUP)

        assert aportes == [(CUP.date_from, CUP.date_to)]

    def test_only_the_kpis_read_the_comparison_period_s_too(self, catalog, aportes) -> None:
        with board.Board(catalog, CUP, scope_pairs=None, compare_coupons=True) as b:
            b.kpis()

        assert sorted(aportes) == sorted([(CUP.date_from, CUP.date_to), board.previous_period(CUP)])

    def test_aportes_add_to_the_total_and_markup_with_sell_out(self, catalog, aportes) -> None:
        row = _rows(catalog, CUP)["31"]

        # S4: income, the sign is positive. Total Gauss itself never changes.
        assert (row.tg, row.costo) == (_d("20.00"), _d("100.00"))
        assert row.cupon_aportes == _d("6.00")
        assert row.sell_out == _d("5.00")
        assert row.total_gauss_cupones == row.total_gauss_so + _d("6.00") == _d("31.00")
        assert row.markup_cupones == _d("31") > row.markup_so
        assert cupones_of(row) == CuponesFigures(cupon_aportes=6.0, total_gauss=31.0, markup_pct=31.0)

    def test_a_row_without_aportes_nor_sell_out_shows_its_total_gauss_and_markup(self, catalog, aportes) -> None:
        row = _rows(catalog, CUP)["33"]

        assert row.cupon_aportes == _d("0")
        assert (row.total_gauss_cupones, row.markup_cupones) == (row.tg, row.markup)

    def test_a_line_without_a_known_total_gauss_takes_no_aporte(self, catalog, aportes) -> None:
        row = _rows(catalog, CUP)["35"]

        assert row.cupon_aportes == _d("0")
        assert row.total_gauss_cupones == row.tg

    def test_with_no_aporte_at_all_the_figures_are_the_ones_the_board_shows(self, catalog, monkeypatch) -> None:
        monkeypatch.setattr(board, "line_aportes", lambda db, desde, hasta: {})

        for row in _rows(catalog, CUP).values():
            assert row.cupon_aportes == _d("0")
            so = row.total_gauss_so is not None
            shown = (row.total_gauss_so, row.markup_so) if so else (row.tg, row.markup)
            assert (row.total_gauss_cupones, row.markup_cupones) == shown

    def test_sorts_by_the_total_with_coupons(self, catalog, aportes) -> None:
        f = dataclasses.replace(CUP, sort="total_gauss_cupones", sort_desc=True)
        with board.Board(catalog, f, scope_pairs=None) as b:
            keys = [row.key for row in b.page(None)]

        # 32: 40 + 4 + 4; 31: 20 + 5 + 6; the rest at most 10.
        assert keys[:2] == ["32", "31"]

    def test_sorts_by_the_markup_with_coupons(self, catalog, aportes) -> None:
        f = dataclasses.replace(CUP, sort="markup_cupones", sort_desc=True)
        with board.Board(catalog, f, scope_pairs=None) as b:
            keys = [row.key for row in b.page(None)]

        # 31: 31 / 100; 32: 48 / 200; 33: 10 / 50; 34 and 35 have no markup: last.
        assert keys[:3] == ["31", "32", "33"]

    @pytest.mark.parametrize("sort", ["total_gauss_cupones", "markup_cupones"])
    @pytest.mark.parametrize("descending", [True, False])
    def test_the_sql_sort_orders_like_the_row_property(self, catalog, aportes, sort, descending) -> None:
        f = dataclasses.replace(CUP, sort=sort, sort_desc=descending)
        with board.Board(catalog, f, scope_pairs=None) as b:
            rows = b.page(None)

        values = [getattr(row, sort) for row in rows]
        filled = [v for v in values if v is not None]
        assert values[: len(filled)] == filled
        assert filled == sorted(filled, reverse=descending)

    def test_kpis_sum_the_rows(self, catalog, aportes) -> None:
        with board.Board(catalog, CUP, scope_pairs=None) as b:
            k = b.kpis()

        assert k.cupon_aportes == _d("10.00")
        assert k.total_gauss_cupones == k.total_gauss_so + _d("10.00") == k.tg + _d("19.00")
        assert k.markup_cupones == board.markup_of(k.mtg + k.m_sell_out + k.m_cupon_aportes, k.costo)

    def test_the_kpis_start_from_the_big_total_sell_out_without_product_included(
        self, catalog, aportes, monkeypatch
    ) -> None:
        remanente = board.Remanente(monto_ars=_d("50.00"), pendientes=0, estimados=0)
        monkeypatch.setattr(board.Board, "remanente", lambda self, *_: remanente)
        with board.Board(catalog, CUP, scope_pairs=None) as b:
            k, rows = b.kpis(), b.page(None)

        assert k.sell_out_remanente == _d("50.00")
        assert k.total_gauss_cupones == k.total_gauss_so + _d("10.00")
        # The rows carry everything but that sell out, which no product has.
        assert k.total_gauss_cupones == sum(row.total_gauss_cupones for row in rows) + _d("50.00")

    def test_the_group_view_sums_its_products(self, catalog, aportes) -> None:
        f = dataclasses.replace(CUP, group_by="group", dimension="marca")
        with board.Board(catalog, f, scope_pairs=None) as b:
            nodes = {row.key: row for row in b.group_page(None)}

        # 31 and 32: Total Gauss 60, sell out 5 + 4, aportes 6 + 4.
        assert nodes["TP-LINK"].total_gauss_cupones == _d("79.00")

    def test_the_publication_view_carries_them(self, catalog, aportes) -> None:
        rows = _rows(catalog, dataclasses.replace(CUP, group_by="publication"))

        assert rows["MLA932"].total_gauss_cupones == _d("48.00")

    def test_costos_tp_composes(self, catalog, aportes) -> None:
        f = dataclasses.replace(CUP, costos_tp=True, tp_store_ids=TP_STORES)
        rows = _rows(catalog, f)

        # 31 sells in the Gauss store: unchanged.
        assert rows["31"].total_gauss_cupones == _d("31.00")
        # 32 sells in the TP store without a TP cost: no TP profit is counted, so neither are its sell out nor its aporte.
        assert (rows["32"].tg, rows["32"].cupon_aportes) == (_d("0"), _d("0"))
        assert (rows["32"].total_gauss_cupones, rows["32"].markup_cupones) == (_d("0"), None)


@pytest.mark.postgres
def test_a_failing_aportes_read_leaves_total_gauss_and_the_board_up(catalog, monkeypatch) -> None:
    def broken(db, desde, hasta):
        raise OperationalError("SELECT 1", {}, Exception("boom"))

    monkeypatch.setattr(board, "line_aportes", broken)
    row = _rows(catalog, CUP)["31"]
    assert (row.cupon_aportes, row.total_gauss_cupones) == (_d("0"), row.total_gauss_so)


@pytest.mark.postgres
def test_the_aportes_are_read_once_per_request_for_every_page(catalog, aportes) -> None:
    _rows(catalog, CUP)
    _rows(catalog, CUP)
    assert len(aportes) == 1


@pytest.fixture()
def no_remanente(monkeypatch) -> None:
    """A filtered board asks which monto total campaigns reach its products: those tables are not in this catalog."""
    monkeypatch.setattr(board.Board, "remanente", lambda self, *_: None)


def _pay_coupon(db, order_id: int, payment_id: int, fee: int, status: str = "approved") -> None:
    db.execute(
        text(
            "INSERT INTO ml_payments_ops (payment_id, order_id, status) VALUES (:p, :o, :status);"
            "INSERT INTO ml_payment_charges (payment_id, name, type, amount, refunded) "
            "VALUES (:p, 'coupon_fee', 'coupon', :fee, 0)"
        ),
        {"p": payment_id, "o": order_id, "fee": fee, "status": status},
    )


@pytest.fixture()
def paid_coupons(catalog):
    """Seller coupons: 5 on the sale of 31 with an aporte, 7 on the one of 32 without any, 9 on 35's, whose Total
    Gauss is not known yet."""
    for n, fee in ((1, 5), (4, 7), (7, 9)):
        _pay_coupon(catalog, ORDER + n, 880000 + n, fee)
    catalog.flush()
    return catalog


def _kpis(db, f):
    with board.Board(db, f, scope_pairs=None, compare_coupons=True) as b:
        return b.kpis()


@pytest.mark.postgres
class TestCouponCost:
    def test_sums_the_coupons_of_the_sales_total_gauss_counts(self, paid_coupons, aportes) -> None:
        k = _kpis(paid_coupons, CUP)

        # 35's coupon is out, like its profit.
        assert k.cupon_costo == _d("12.00")
        assert k.total_gauss_cupones == k.total_gauss_so + k.cupon_aportes

    @pytest.mark.parametrize(
        ("status", "cost"), [("rejected", "12.00"), ("cancelled", "12.00"), ("in_mediation", "15.00")]
    )
    def test_only_the_payments_the_net_counts(self, paid_coupons, aportes, status, cost) -> None:
        _pay_coupon(paid_coupons, ORDER + 1, 880050, 3, status)

        assert _kpis(paid_coupons, CUP).cupon_costo == _d(cost)

    def test_follows_the_filters(self, paid_coupons, aportes, no_remanente) -> None:
        assert _kpis(paid_coupons, dataclasses.replace(CUP, stores=("57997",))).cupon_costo == _d("5.00")
        assert _kpis(paid_coupons, dataclasses.replace(CUP, stores=("2645",))).cupon_costo == _d("7.00")

    def test_costos_tp_leaves_out_what_its_total_leaves_out(self, paid_coupons, aportes) -> None:
        f = dataclasses.replace(CUP, costos_tp=True, tp_store_ids=TP_STORES)

        # 32 has no TP cost: its profit is not in the total, so its coupon is not either.
        assert _kpis(paid_coupons, f).cupon_costo == _d("5.00")

    def test_without_the_coupon_figures_it_is_not_read(self, paid_coupons, aportes) -> None:
        assert _kpis(paid_coupons, ON).cupon_costo is None

    def test_no_coupon_is_zero(self, catalog, aportes) -> None:
        assert _kpis(catalog, CUP).cupon_costo == _d("0")

    @pytest.mark.parametrize(("tg", "logi"), [("40", "2.00"), ("0", "4.00")])
    def test_a_sale_of_two_brands_splits_its_coupon_as_its_total_gauss(
        self, catalog, aportes, no_remanente, tg, logi
    ) -> None:
        # Costs 30 and 10: the second line has a quarter of the Total Gauss, so of the coupon of 8. With a Total Gauss
        # of 0 there is no part to read: by units.
        order_id = ORDER + 20
        _order(catalog, order_id, [(31, "MLA931", 1, _d("30")), (33, "MLA933", 1, _d("10"))], tg=tg, costo="40")
        _group(catalog, f"o:{order_id}", [order_id], NOW - timedelta(hours=3))
        _pay_coupon(catalog, order_id, 880020, 8)
        if settings.METRICAS_SALE_LINES_ENABLED:
            lines = sale_lines(sqlite=False, queue=False, keyed=True, tp=True)
            stored = select(*(lines.c[n] for n in STORED_COLUMNS)).where(lines.c.order_id == order_id)
            catalog.execute(insert(MlSaleLine.__table__).from_select(list(STORED_COLUMNS), stored))
        catalog.flush()

        assert _kpis(catalog, dataclasses.replace(CUP, marcas=("Logi",))).cupon_costo == _d(logi)
        assert _kpis(catalog, CUP).cupon_costo == _d("8.00")


@pytest.fixture()
def previous(catalog, monkeypatch):
    """The comparison period: one sale of 33 (tg10/c50) with an ARS sell out of 3 and an aporte of 2."""
    order_id = ORDER + 30
    prev_from, _ = board.previous_period(CUP)
    at = datetime.combine(prev_from, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=15)
    _order(catalog, order_id, [(33, "MLA933", 1, _d("50"))], tg="10", costo="50")
    _group(catalog, f"o:{order_id}", [order_id], at)
    line = catalog.execute(text("SELECT id FROM ml_order_items_ops WHERE order_id = :o"), {"o": order_id}).scalar_one()
    catalog.execute(text("INSERT INTO sell_out_consumos VALUES (1, 'ml', :line, 3, NULL)"), {"line": line})
    if settings.METRICAS_SALE_LINES_ENABLED:
        lines = sale_lines(sqlite=False, queue=False, keyed=True, tp=True)
        stored = select(*(lines.c[n] for n in STORED_COLUMNS)).where(lines.c.order_id == order_id)
        catalog.execute(insert(MlSaleLine.__table__).from_select(list(STORED_COLUMNS), stored))
    catalog.flush()

    def fake(db, desde, hasta):
        if (desde, hasta) == (CUP.date_from, CUP.date_to):
            return dict(APORTES)
        return {(order_id, "MLA933"): _d("2")}

    monkeypatch.setattr(board, "line_aportes", fake)
    return catalog


@pytest.mark.postgres
class TestTheChangeAgainstThePreviousPeriod:
    """Owner (30/12): the change next to the big figure compares that very figure, with sell out and coupons."""

    def test_compares_the_total_and_the_markup_with_sell_out_and_coupons(self, previous) -> None:
        k = _kpis(previous, CUP)
        card = kpi_cupones_of(k)

        assert (k.prev_tg, k.prev_costo) == (_d("10.00"), _d("50.00"))
        assert (k.prev_total_gauss_cupones, k.prev_markup_cupones) == (_d("15.00"), _d("30"))
        assert card.total_gauss_delta_pct == delta_pct(k.total_gauss_cupones, _d("15"))
        assert card.markup_delta_pp == round(float(k.markup_cupones - _d("30")), 1)
        # Not the change of the figure without them.
        assert card.total_gauss_delta_pct != delta_pct(k.tg, k.prev_tg)

    def test_is_the_figure_that_period_shows_by_itself(self, previous) -> None:
        k = _kpis(previous, CUP)
        prev_from, prev_to = board.previous_period(CUP)
        previous.info.pop("ml_coupon_line_aportes", None)
        alone = _kpis(previous, dataclasses.replace(CUP, date_from=prev_from, date_to=prev_to))

        assert k.prev_total_gauss_cupones == alone.total_gauss_cupones
        assert k.prev_markup_cupones == alone.markup_cupones

    def test_follows_the_filters(self, previous, no_remanente) -> None:
        k = _kpis(previous, dataclasses.replace(CUP, marcas=("TP-Link",)))

        assert (k.prev_total_gauss_cupones, k.prev_markup_cupones) == (_d("0"), None)
        assert kpi_cupones_of(k).total_gauss_delta_pct is None

    def test_adds_that_period_s_sell_out_without_product(self, previous, monkeypatch) -> None:
        asked = []

        def remanente(self, *period):
            asked.append(period)
            return board.Remanente(monto_ars=_d("40.00") if period else _d("0"), pendientes=0, estimados=0)

        monkeypatch.setattr(board.Board, "remanente", remanente)
        k = _kpis(previous, CUP)

        assert k.prev_total_gauss_cupones == _d("55.00")
        assert k.prev_markup_cupones == _d("30")
        assert board.previous_period(CUP) in asked

    def test_costos_tp_compares_its_own_total(self, previous) -> None:
        k = _kpis(previous, dataclasses.replace(CUP, costos_tp=True, tp_store_ids=TP_STORES))

        # 33 sells in the Gauss store: its figures do not change.
        assert k.prev_total_gauss_cupones == k.prev_tg + _d("5.00")

    def test_costos_tp_tells_the_aportes_of_the_sales_total_tp_counts(self, previous) -> None:
        f = dataclasses.replace(CUP, costos_tp=True, tp_store_ids=TP_STORES)
        # 32 has no TP cost: its aporte is not in Total TP. 31's is the Gauss store's.
        assert _kpis(previous, f).tp_cupon_aportes == _d("0")
        # Without "Costos TP" there is no Total TP to tell them of.
        assert _kpis(previous, CUP).tp_cupon_aportes is None

    def test_with_no_coupon_in_the_period_nothing_is_compared(self, previous, monkeypatch) -> None:
        monkeypatch.setattr(board, "line_aportes", lambda db, desde, hasta: {})
        k = _kpis(previous, CUP)

        assert (k.prev_total_gauss_cupones, k.prev_markup_cupones) == (None, None)
        assert kpi_cupones_of(k).total_gauss_delta_pct is None

    def test_a_failed_read_compares_nothing(self, previous, monkeypatch) -> None:
        def broken(db, desde, hasta):
            if (desde, hasta) == (CUP.date_from, CUP.date_to):
                return dict(APORTES)
            raise OperationalError("SELECT 1", {}, Exception("boom"))

        monkeypatch.setattr(board, "line_aportes", broken)
        card = kpi_cupones_of(_kpis(previous, CUP))

        assert card.cupon_aportes == 10.0
        assert (card.total_gauss_delta_pct, card.markup_delta_pp) == (None, None)


def test_a_smaller_loss_is_a_rise() -> None:
    assert delta_pct(-50, -100) == 50.0
    assert delta_pct(-150, -100) == -50.0
    assert delta_pct(10, -100) == 110.0
    assert delta_pct(50, 100) == -50.0
