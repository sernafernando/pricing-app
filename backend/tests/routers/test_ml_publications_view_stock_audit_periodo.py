"""Auditoría de stock by period (the audit view on the Métricas ML page, S6/S8): `date_from` / `date_to` (the Board's
validation) drive the sales columns exactly like the Métricas board over that period, while the stock, the values, the
KPIs and the Rotación figures (ageing, last sale, coverage, rotation) stay as of today. `tipo_excluir` (the twin of
`estado_excluir`) leaves out listing types on every view. Without the params the audit answers what it always did.

Same invented world as `test_ml_publications_view_stock_audit`; the Board rows are hand-made, one set per period read
(the fake records the `periodo` of each read)."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from app.services.ml_daily_metrics import board
from app.services.ml_publications.view import stock_audit
from tests.costo_si_lista import costo_si_lista  # noqa: F401
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    EXPORT_URL,
    URL,
    auditor,
    board_row,
    started,
)

pytestmark = pytest.mark.usefixtures("costo_si_lista")

ITEMS_URL = "/api/ml-publications/view/items"
METRICAS, GANANCIA = "ml_metricas.ver", "ml_metricas.ver_ganancia"
PAST = {"date_from": "2026-11-01", "date_to": "2026-11-10"}
LAST_SALE = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)


def today() -> date:
    return board.today_business()


def rows_of(units: int, gross: float, tg: float, costo: float, *, d7: int, d30: int, last=None):
    row = board_row("X", d7=d7, d30=d30, gross=gross, tg=tg, costo=costo, last_sale_at=last)
    row.units = units  # the units over the period: the Board's `units` column
    return row


def fixed_row(mla: str):
    """Over the fixed window up to today: what the Rotación group reads (MLA10 sold 6 in 30 days, last on 15/12)."""
    return {"MLA10": rows_of(6, 6000.0, 600.0, 3000.0, d7=2, d30=6, last=LAST_SALE)}.get(mla)


def period_row(mla: str):
    """Over the asked period (a past one): other units, money and windows (ending on its `date_to`)."""
    return {"MLA10": rows_of(4, 4000.0, 400.0, 2000.0, d7=1, d30=5)}.get(mla)


@pytest.fixture()
def reads(monkeypatch) -> list[Any]:
    """The Board by publication: the period's rows when a `periodo` is asked, the fixed window's otherwise; every read
    is recorded as its `periodo` (None: the fixed window up to today)."""
    seen: list[Any] = []

    def metrics(db, mlas, sell_in_out=False, *, periodo=None):
        seen.append(periodo)
        pick = fixed_row if periodo is None else period_row
        return {mla: pick(mla) for mla in mlas if pick(mla) is not None}

    monkeypatch.setattr(stock_audit, "metrics_by_mla", metrics)
    monkeypatch.setattr(stock_audit, "fulfillment_by_mla", lambda db, mlas, *, periodo=None: {})
    monkeypatch.setattr(stock_audit, "summed_sales", stock_audit.summed_from_rows)
    return seen


def get(client, headers, url: str = URL, **params):
    return client.get(url, headers=headers, params=params)


def body_of(client, headers, url: str = URL, **params) -> dict:
    response = get(client, headers, url, **params)
    assert response.status_code == 200, response.text
    return response.json()


def notebook(body: dict) -> dict:
    return next(row for row in body["rows"] if row["product_item_id"] == 100)


ROTATION = (
    "ultima_venta",
    "ultima_venta_dias",
    "ageing_dias",
    "dias_cobertura",
    "cobertura_infinita",
    "rotacion",
    "stock_promedio",
    "stock_promedio_dias",
    "stock_actual",
    "vendidas_30d",
    "por_origen",
)


@pytest.mark.postgres
class TestPeriodDrivesTheSales:
    def test_the_period_is_the_boards_for_money_markup_and_units(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS, GANANCIA)
        ventas = notebook(body_of(client, auditor, **PAST))["ventas"]
        assert ventas["facturado_30d"] == 4000.0  # over the period, key kept
        assert ventas["total_gauss_30d"] == 400.0
        assert ventas["markup_30d"] == 20.0  # 400 over a cost of 2000
        assert ventas["unidades_periodo"] == 4  # the period's own units
        assert (ventas["unidades_7d"], ventas["unidades_30d"]) == (1, 5)  # the windows ending on date_to

    def test_the_rotation_group_stays_as_of_today_with_a_past_period(
        self, client, auditor, db, rol_admin, reads
    ) -> None:
        grant(db, rol_admin, METRICAS, GANANCIA)
        without = notebook(body_of(client, auditor))["ventas"]
        asked = notebook(body_of(client, auditor, **PAST))["ventas"]
        assert {key: asked[key] for key in ROTATION} == {key: without[key] for key in ROTATION}
        assert asked["vendidas_30d"] == 6  # the fixed window, not the period's 5
        assert asked["ultima_venta"] is not None

    def test_a_past_period_reads_the_period_and_the_fixed_window_apart(
        self, client, auditor, db, rol_admin, reads
    ) -> None:
        grant(db, rol_admin, METRICAS)
        body_of(client, auditor, **PAST)
        assert sorted(reads, key=lambda p: p is not None) == [None, (date(2026, 11, 1), date(2026, 11, 10))]

    def test_a_period_ending_today_is_one_read(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS)
        week = (today() - timedelta(days=6), today())
        body = body_of(client, auditor, date_from=week[0].isoformat(), date_to=week[1].isoformat())
        assert reads == [week]
        assert body["periodo"] == {"date_from": week[0].isoformat(), "date_to": week[1].isoformat()}

    def test_the_response_says_the_applied_period(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS)
        assert body_of(client, auditor, **PAST)["periodo"] == {"date_from": "2026-11-01", "date_to": "2026-11-10"}

    def test_the_stock_and_the_kpis_never_follow_the_period(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS)
        plain, asked = body_of(client, auditor), body_of(client, auditor, **PAST)
        assert asked["kpis"] == plain["kpis"]
        assert [(r["erp"], r["full"], r["total"]) for r in asked["rows"]] == [
            (r["erp"], r["full"], r["total"]) for r in plain["rows"]
        ]


@pytest.mark.postgres
class TestWithoutAPeriod:
    def test_the_audit_is_the_one_it_always_was(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS, GANANCIA)
        body = body_of(client, auditor)
        assert reads == [None]  # one read of the fixed window: no period given to the Board
        ventas = notebook(body)["ventas"]
        assert (ventas["unidades_7d"], ventas["unidades_30d"], ventas["facturado_30d"]) == (2, 6, 6000.0)
        assert ventas["unidades_periodo"] == 6  # the 30 days
        applied = {"date_from": (today() - timedelta(days=29)).isoformat(), "date_to": today().isoformat()}
        assert body["periodo"] == applied

    def test_the_default_dates_are_the_boards(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS)
        explicit = body_of(client, auditor, date_to=today().isoformat())
        assert explicit == body_of(client, auditor)
        assert reads == [None, None]


@pytest.mark.postgres
class TestPeriodValidation:
    """The Board's own 422s (`GET /ml-metricas/board`): same messages."""

    @pytest.mark.parametrize(
        ("params", "detail"),
        [
            ({"date_from": "ayer"}, "date_from inválida (YYYY-MM-DD): 'ayer'"),
            ({"date_to": "2026-13-01"}, "date_to inválida (YYYY-MM-DD): '2026-13-01'"),
            ({"date_from": "2026-11-10", "date_to": "2026-11-01"}, "date_from es posterior a date_to"),
            (
                {"date_from": "2000-12-31", "date_to": "2001-01-02"},
                "Fechas fuera de rango: entre 2001-01-01 y 2100-12-31",
            ),
            ({"date_from": "2025-01-01", "date_to": "2026-11-01"}, "El período no puede superar 366 días"),
        ],
    )
    def test_a_bad_period_is_the_boards_422(self, client, auditor, reads, params, detail) -> None:
        for url in (URL, EXPORT_URL):
            response = get(client, auditor, url, **params)
            assert response.status_code == 422, (url, response.text)
            assert detail in response.text
        assert reads == []

    def test_the_board_answers_the_same_message(self, client, auditor, db, rol_admin) -> None:
        grant(db, rol_admin, METRICAS)
        asked = {"date_from": "2026-11-10", "date_to": "2026-11-01"}
        assert "date_from es posterior a date_to" in get(client, auditor, "/api/ml-metricas/board", **asked).text


@pytest.mark.postgres
class TestTipoExcluir:
    """The twin of `estado_excluir`: product 100 has MLA10 (clásica) and MLA11 (premium); a clásica of its own."""

    def test_it_leaves_out_a_listing_type_on_the_audit(self, client, auditor) -> None:
        assert notebook(body_of(client, auditor))["publications_count"] == 2
        assert notebook(body_of(client, auditor, tipo_excluir="premium"))["publications_count"] == 1
        assert notebook(body_of(client, auditor, tipo_excluir="clasica"))["publications_count"] == 1

    def test_tipo_still_keeps_only_the_listing_type(self, client, auditor) -> None:
        assert notebook(body_of(client, auditor, tipo="premium"))["publications_count"] == 1

    def test_it_applies_to_the_items_view(self, client, auditor, db, rol_admin) -> None:
        grant(db, rol_admin, "ml_ops.ver")
        ids = lambda **p: {i["item_id"] for i in body_of(client, auditor, ITEMS_URL, **p)["items"]}  # noqa: E731
        assert {"MLA10", "MLA11"} <= ids()
        assert "MLA11" not in ids(tipo_excluir="premium") and "MLA10" in ids(tipo_excluir="premium")
        assert ids(tipo_excluir="clasica") & {"MLA10", "MLA12", "MLA20"} == set()

    def test_an_unknown_type_is_a_422_naming_the_param(self, client, auditor) -> None:
        response = get(client, auditor, tipo_excluir="gold")
        assert response.status_code == 422
        assert "tipo_excluir" in response.text


def sheet(client, headers, **params) -> tuple[list[str], list[dict]]:
    response = client.get(EXPORT_URL, headers=headers, params=params)
    assert response.status_code == 200, response.text
    rows = list(load_workbook(BytesIO(response.content)).active.iter_rows(values_only=True))
    return list(rows[0]), [dict(zip(rows[0], row)) for row in rows[1:]]


@pytest.mark.postgres
class TestExportFollowsThePeriod:
    LABEL = "2026-11-01 a 2026-11-10"

    def test_the_period_figures_say_the_period_in_their_header(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS, GANANCIA)
        header, rows = sheet(client, auditor, **PAST)
        for name in (
            f"Facturado {self.LABEL}",
            f"Total Gauss {self.LABEL}",
            f"Markup real {self.LABEL}",
            f"Ventas {self.LABEL}",
        ):
            assert name in header, name
        assert not {"Facturado 30D", "Total Gauss 30D", "Markup real 30D"} & set(header)
        assert {"Ventas 7D", "Ventas 30D"} <= set(header)  # the windows ending on the period's last day
        row = next(r for r in rows if r["Código"] == "C100")
        assert row[f"Facturado {self.LABEL}"] == 4000
        assert row[f"Ventas {self.LABEL}"] == 4
        assert row["Ventas 30D"] == 5
        assert row[f"Total Gauss {self.LABEL}"] == 400

    def test_without_a_period_the_sheet_is_the_one_it_always_was(self, client, auditor, db, rol_admin, reads) -> None:
        grant(db, rol_admin, METRICAS, GANANCIA)
        header, rows = sheet(client, auditor)
        assert {"Facturado 30D", "Total Gauss 30D", "Markup real 30D"} <= set(header)
        assert not [h for h in header if h and h.startswith("Ventas 20")]
        assert next(r for r in rows if r["Código"] == "C100")["Facturado 30D"] == 6000


@pytest.mark.postgres
class TestSortByPeriodUnits:
    def test_unidades_periodo_orders_the_rows_by_the_period_units_desc_by_default(
        self, client, auditor, db, rol_admin, reads
    ) -> None:
        grant(db, rol_admin, METRICAS)
        body = body_of(client, auditor, orden="unidades_periodo", **PAST)
        assert body["orden"] == "unidades_periodo"
        assert body["rows"][0]["product_item_id"] == 100  # the only product with sales in the period (4 units)
        asc = body_of(client, auditor, orden="unidades_periodo", dir="asc", **PAST)
        assert asc["rows"][-1]["product_item_id"] == 100

    def test_it_needs_the_sales_permission_like_unidades_30d(self, client, auditor) -> None:
        for orden in ("unidades_30d", "unidades_periodo"):
            response = get(client, auditor, orden=orden)
            assert response.status_code == 403, orden
            assert METRICAS in response.text


@pytest.mark.postgres
class TestFacetsPromo:
    FACETS = f"{URL}/facets"

    def test_it_counts_the_publications_with_and_without_a_started_promotion(self, client, auditor) -> None:
        # MLA12 is the only started one (the `started` fixture); the audit's publications are MLA10-12, 20, 30, 40
        promo = body_of(client, auditor, self.FACETS)["promo"]
        assert promo["con_promo"] == 1
        assert promo["sin_promo"] >= 4

    def test_it_follows_the_filters_but_not_its_own_promo_aplicada(self, client, auditor) -> None:
        plain = body_of(client, auditor, self.FACETS)["promo"]
        assert body_of(client, auditor, self.FACETS, promo_aplicada="con")["promo"] == plain
        assert body_of(client, auditor, self.FACETS, tipo="premium")["promo"] == {"con_promo": 0, "sin_promo": 1}

    def test_it_is_null_when_the_promotions_database_is_down(self, client, auditor, monkeypatch) -> None:
        from app.routers import ml_publications_view

        def down(*args, **kwargs):
            raise RuntimeError("ML_WEBHOOK_DB_URL not set")

        ml_publications_view.STARTED_PROMOTIONS.reset()
        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", down)
        try:
            body = body_of(client, auditor, self.FACETS)
        finally:
            ml_publications_view.STARTED_PROMOTIONS.reset()
        assert body["promo"] is None  # never a made-up zero
        assert body["product"]["marcas"] == ["Marca"]  # the rest of the answer stays

    def test_the_marca_list_is_still_there(self, client, auditor) -> None:
        assert body_of(client, auditor, self.FACETS)["product"]["marcas"] == ["Marca"]
