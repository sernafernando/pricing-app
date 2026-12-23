"""auditoria-kpis-metricas: the audit's own filters on the board with the ventas por fuera, on real Postgres
(`Board._within` reads its sets as arrays there). A fuera sale has no publication: "Promo aplicada" keeps the sales of
the products the audit lists for it, and so do the store, status and type on Por fuera (`fuera_by_publication`), while
on Todo those three narrow the ML sales only, as Métricas does. Invented data of `test_board_canal_postgres`."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import date

import pytest

from app.routers import ml_metricas
from app.services.ml_publications.view import stock_audit
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 (fixtures)
    LIBRO,
    MONITOR,
    _doc,
    _env,
    _get,
    _libro,
    _ml_sale,
    _monitor,
    _products,
    _pub,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres


@pytest.fixture()
def sales(db, monkeypatch):
    """ML: the monitor 200 on MLA9001 (promotion started) and 300 on MLA9002, the book 500 on MLA9003. Por fuera: the
    monitor 1210, the book 2210 (VAT included)."""
    _products(db)
    _pub(db, 1, "MLA9001", MONITOR, 57997)
    _pub(db, 2, "MLA9002", MONITOR, 2645)
    _pub(db, 3, "MLA9003", LIBRO, 2645)
    _ml_sale(db, MONITOR, "MLA9001", date(2026, 9, 5), gross="200")
    _ml_sale(db, MONITOR, "MLA9002", date(2026, 9, 6), gross="300")
    _ml_sale(db, LIBRO, "MLA9003", date(2026, 9, 7), gross="500")
    _doc(db, date(2026, 9, 10), "1210", [_monitor("1000", "800")])
    _doc(db, date(2026, 9, 11), "2210", [_libro("2000", "1500")])
    monkeypatch.setattr(ml_metricas, "fetch_mlas_with_started", lambda: {"MLA9001"})


@pytest.fixture()
def products(monkeypatch):
    """What the audit lists for a publication filter and finds with stock; the filters asked for."""
    asked: list = []

    def set_to(filtered=(), stocked=()) -> list:
        monkeypatch.setattr(stock_audit, "filtered_products", lambda db, f: asked.append(f) or frozenset(filtered))
        monkeypatch.setattr(stock_audit, "stocked_products", lambda db, f: frozenset(stocked))
        return asked

    return set_to


def _gross(client, **params) -> float:
    return _get(client, **params)["kpis"]["gross"]["value"]


def _by_canal(client, **params) -> tuple:
    kpis = _get(client, canal="todo", **params)["kpis"]
    return kpis["por_canal"]["ml"]["gross"], kpis["por_canal"]["fuera"]["gross"]


def test_promo_aplicada_on_ml(client, sales) -> None:
    assert _gross(client, promo_aplicada="con") == 200.0
    assert _gross(client, promo_aplicada="sin") == 800.0


def test_promo_aplicada_on_todo_and_por_fuera_keeps_the_products_with_such_a_publication(
    client, sales, products
) -> None:
    products(filtered=[MONITOR])
    assert _by_canal(client, promo_aplicada="con") == (200.0, 1210.0)
    assert _gross(client, canal="fuera", promo_aplicada="con") == 1210.0
    products(filtered=[MONITOR, LIBRO])
    assert _by_canal(client, promo_aplicada="sin") == (800.0, 3420.0)


def test_ocultar_sin_stock_on_the_three_channels(client, sales, products) -> None:
    products(stocked=[LIBRO])
    assert _gross(client, ocultar_sin_stock="true") == 500.0
    assert _gross(client, canal="fuera", ocultar_sin_stock="true") == 2210.0
    assert _by_canal(client, ocultar_sin_stock="true") == (500.0, 2210.0)


def test_the_store_moves_por_fuera_only_when_asked_by_publication(client, sales, products) -> None:
    asked = products(filtered=[MONITOR])
    assert _gross(client, canal="fuera", stores="57997") == 3420.0  # as Métricas always answered
    assert asked == []
    assert _gross(client, canal="fuera", stores="57997", fuera_by_publication="true") == 1210.0
    assert asked[0].stores == (57997,)


def test_on_todo_the_store_narrows_the_ml_sales_only_as_metricas_does(client, sales, products) -> None:
    products(filtered=[MONITOR])
    assert _by_canal(client, stores="57997", fuera_by_publication="true") == (200.0, 3420.0)


def test_every_por_fuera_figure_follows_the_filter(client, sales, products) -> None:
    products(filtered=[MONITOR])
    kpis = _get(client, canal="fuera", promo_aplicada="con")["kpis"]
    assert (kpis["units"]["value"], kpis["fuera"]["comprobantes"], sum(kpis["gross"]["series"])) == (1, 1, 1210.0)
