"""auditoria-kpis-metricas (owner, 23/12: "auditoría de stock le falta todos los kpi de métricas"): the Auditoría de
stock shows the Métricas KPIs from the very same `/ml-metricas/board`, so the audit's own filters exist there too:
`promo_aplicada` (con | sin) and `ocultar_sin_stock`. They narrow the universe of the board: every KPI, its series, its
comparison and every row follow, and a board that is not asked for them is the one it always was (its bytes are pinned
by `test_ml_metricas_board_canal_router`). SQLite, on the seeded ML board of `test_ml_metricas_board_router`: p11 sold
5 on MLA1 (500, clásica active) and 1 on MLA2 (100, paused), p14 sold 1 on MLA5 (150), p12 and p13 nothing."""

from __future__ import annotations

import pytest

from app.routers import ml_metricas
from app.services.ml_publications.view import stock_audit
from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _frozen_clock,
    _get,
    bg_sessions,
    board_data,
)

pytestmark = pytest.mark.usefixtures("board_data")


@pytest.fixture()
def promos(monkeypatch):
    """The MLAs with a started promotion."""

    def set_to(*mlas: str) -> None:
        monkeypatch.setattr(ml_metricas, "fetch_mlas_with_started", lambda: set(mlas))

    set_to("MLA1")
    return set_to


@pytest.fixture()
def stocked(monkeypatch):
    """The products the audit finds with stock, and the filters it was asked for."""
    asked: list = []

    def set_to(*products: int) -> None:
        def fake(db, f, *, buildable=False):
            asked.append(f)
            return frozenset(products)

        monkeypatch.setattr(stock_audit, "stocked_products", fake)

    set_to(11)
    return set_to, asked


def _figures(body: dict) -> tuple:
    kpis = body["kpis"]
    return kpis["units"]["value"], kpis["gross"]["value"], kpis["total_gauss"]["value"], kpis["operations"]["value"]


def test_the_audits_request_gives_the_kpis_metricas_shows(client, admin_auth_headers):
    """The audit asks for one row and no sort; Métricas for a page of its own. The KPIs cover the whole set."""
    metricas = _get(client, admin_auth_headers, sort="units", sort_dir="asc", limit=50, solo_con_ventas="true")
    assert _get(client, admin_auth_headers, limit=1, solo_con_ventas="true")["kpis"] == metricas["kpis"]


class TestPromoAplicada:
    def test_con_keeps_what_the_publications_with_a_promotion_sold(self, client, admin_auth_headers, promos):
        body = _get(client, admin_auth_headers, promo_aplicada="con")

        assert _figures(body) == (5, 500.0, 90.0, 2)
        assert [row["key"] for row in body["rows"]] == ["11"]
        assert sum(body["kpis"]["units"]["series"]) == 5
        assert body["kpis"]["rows_with_sales"] == {"value": 1, "of_total": 1}

    def test_sin_leaves_them_out(self, client, admin_auth_headers, promos):
        body = _get(client, admin_auth_headers, promo_aplicada="sin")

        assert _figures(body) == (2, 250.0, 20.0, 2)
        assert sum(body["kpis"]["gross"]["series"]) == 250.0

    def test_the_comparison_period_follows_it_too(self, client, admin_auth_headers, promos):
        # Before: MLA1 sold 100 and MLA5 150; now MLA1 500 (+400%), the others 250 (MLA5's 150 before: +66.7%).
        assert _get(client, admin_auth_headers, promo_aplicada="con")["kpis"]["gross"]["delta_pct"] == 400.0
        assert _get(client, admin_auth_headers, promo_aplicada="sin")["kpis"]["gross"]["delta_pct"] == 66.7

    def test_with_no_promotion_started_con_is_nothing_and_sin_everything(self, client, admin_auth_headers, promos):
        promos()

        assert _figures(_get(client, admin_auth_headers, promo_aplicada="con")) == (0, 0.0, 0.0, 0)
        assert (
            _get(client, admin_auth_headers, promo_aplicada="sin")["kpis"] == _get(client, admin_auth_headers)["kpis"]
        )

    def test_the_export_follows_it(self, client, admin_auth_headers, promos):
        response = client.get(f"{URL}/export", params={"promo_aplicada": "con"}, headers=admin_auth_headers)

        assert response.status_code == 200
        assert "Epson" in response.text and "TP-Link" not in response.text

    def test_an_unknown_value_is_a_422(self, client, admin_auth_headers, promos):
        response = client.get(URL, params={"promo_aplicada": "quizas"}, headers=admin_auth_headers)

        assert response.status_code == 422
        assert "quizas" in response.text

    def test_without_the_promotions_database_it_is_a_503_never_the_unfiltered_numbers(
        self, client, admin_auth_headers, monkeypatch
    ):
        def down():
            raise RuntimeError("no promotions database")

        monkeypatch.setattr(ml_metricas, "fetch_mlas_with_started", down)

        response = client.get(URL, params={"promo_aplicada": "con"}, headers=admin_auth_headers)

        assert response.status_code == 503
        assert "promo" in response.text


class TestOcultarSinStock:
    def test_it_keeps_the_products_the_audit_finds_with_stock(self, client, admin_auth_headers, stocked):
        body = _get(client, admin_auth_headers, ocultar_sin_stock="true")

        assert _figures(body) == (6, 600.0, 100.0, 3)
        assert body["kpis"]["rows_with_sales"] == {"value": 1, "of_total": 1}

    def test_no_product_with_stock_is_nothing_never_everything(self, client, admin_auth_headers, stocked):
        set_to, _ = stocked
        set_to()

        body = _get(client, admin_auth_headers, ocultar_sin_stock="true")

        assert (_figures(body), body["total"]) == ((0, 0.0, 0.0, 0), 0)

    def test_the_stock_is_read_under_the_same_publication_filters_and_promo(
        self, client, admin_auth_headers, stocked, promos
    ):
        _, asked = stocked
        _get(
            client,
            admin_auth_headers,
            ocultar_sin_stock="true",
            promo_aplicada="con",
            stores="57997,sin_tienda",
            pub_status="active",
            pub_type_exclude="premium",
            q="epson",
        )

        [f] = asked
        assert (f.stores, f.no_store) == ((57997,), True)
        assert (f.status, f.listing_exclude, f.mla_scope) == (("active",), ("premium",), frozenset({"MLA1"}))
        assert f.q.value == "epson"

    def test_both_filters_and_the_boards_own_are_all_applied(self, client, admin_auth_headers, stocked, promos):
        promos("MLA1", "MLA5")
        both = _get(client, admin_auth_headers, ocultar_sin_stock="true", promo_aplicada="con")
        assert _figures(both) == (5, 500.0, 90.0, 2)
        assert (
            _get(client, admin_auth_headers, ocultar_sin_stock="true", marcas="TP-Link")["kpis"]["units"]["value"] == 0
        )

    def test_off_the_stock_is_never_read(self, client, admin_auth_headers, stocked):
        _, asked = stocked
        assert _get(client, admin_auth_headers, ocultar_sin_stock="false") == _get(client, admin_auth_headers)
        assert asked == []


class TestStockAnywhere:
    """Owner, 23/12, on also counting Full: "sí, pero ponelo como un filtro más"."""

    def test_it_is_one_more_option(self, client, admin_auth_headers, stocked):
        body = _get(client, admin_auth_headers, stock="anywhere")

        assert _figures(body) == (6, 600.0, 100.0, 3)
        assert [row["key"] for row in body["rows"]] == ["11"]

    def test_hidden_and_beside_another_option(self, client, admin_auth_headers, stocked):
        keys = lambda **params: {row["key"] for row in _get(client, admin_auth_headers, **params)["rows"]}  # noqa: E731
        every = keys()

        assert keys(stock_exclude="anywhere") == every - {"11"}
        for erp in ("con_stock", "sin_stock", "sin_dato"):
            assert keys(stock=f"anywhere,{erp}") == keys(stock=erp) | {"11"}

    def test_the_old_options_keep_their_numbers(self, client, admin_auth_headers, stocked):
        before = _get(client, admin_auth_headers)
        after = _get(client, admin_auth_headers, stock_anywhere_count="true")

        assert after["facets"]["stock"].pop("anywhere") == 1
        assert after == before
        assert "anywhere" not in before["facets"]["stock"]

    def test_its_count_ignores_the_chosen_stock_and_follows_the_ageing(self, client, admin_auth_headers, stocked):
        def count(**params):
            return _get(client, admin_auth_headers, stock_anywhere_count="true", **params)["facets"]["stock"][
                "anywhere"
            ]

        assert count(stock="sin_dato") == 1
        counts = [count(ageing=bucket) for bucket in ("up_to_30", "from_31_to_60", "over_60")]
        assert sum(counts) <= 1

    def test_no_product_with_stock_is_nothing_never_everything(self, client, admin_auth_headers, stocked):
        set_to, _ = stocked
        set_to()

        assert _get(client, admin_auth_headers, stock="anywhere")["total"] == 0

    def test_the_full_counted_is_the_filtered_publications(self, client, admin_auth_headers, stocked, promos):
        _, asked = stocked
        _get(client, admin_auth_headers, stock="anywhere", stores="57997", promo_aplicada="con")

        [f] = asked
        assert (f.stores, f.mla_scope) == ((57997,), frozenset({"MLA1"}))

    def test_the_export_follows_it(self, client, admin_auth_headers, stocked):
        response = client.get(f"{URL}/export", params={"stock": "anywhere"}, headers=admin_auth_headers)

        assert response.status_code == 200
        assert "Epson" in response.text and "TP-Link" not in response.text

    def test_by_row_the_audit_decides_every_option(self, client, admin_auth_headers, monkeypatch):
        asked = []

        def fake(db, f, include, exclude):
            asked.append((include, exclude))
            return frozenset({11})

        monkeypatch.setattr(stock_audit, "products_by_stock", fake)
        body = _get(client, admin_auth_headers, stock="sin_stock", stock_by_row="true")

        assert asked == [(("sin_stock",), ())]
        assert [row["key"] for row in body["rows"]] == ["11"]
