"""metricas-vendedor-scope S3 (owner L2: "ganancia, margen y markup es lo que tiene que estar también seccionado"):
on Ventas por fuera, cost (`ventas_fuera.ver_costo`), ganancia (`ventas_fuera.ver_ganancia`, the $ only) and markup
(`ventas_fuera.ver_markup`) are each their own permission, on real Postgres through the HTTP API: the board, "Por
vendedor", the group view (and "Clientes", in its own test file: it reads the GBP mirror), the margin sorts and
the CSV (S4: "never weaker than the screen"). Holding all three is the profit view of before. Every document, customer, product and amount here is INVENTED."""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

import csv
import io

import pytest

from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    FIGURAS_FUERA,
    PERMISOS,
    URL,
    _client,
    _env,
    _get,
    client,
    conn,
    db,
    fuera_engine,
)
from tests.services.ml_daily_metrics.test_board_fuera_vendedores_postgres import _seed

pytestmark = pytest.mark.postgres

COSTO, GANANCIA, MARKUP = "ventas_fuera.ver_costo", "ventas_fuera.ver_ganancia", "ventas_fuera.ver_markup"
SIN_FIGURAS = PERMISOS - FIGURAS_FUERA
# What each permission shows: the keys of a board row and of a "Por vendedor" row.
ROW_KEYS = {COSTO: "costo", GANANCIA: "total_gauss", MARKUP: "markup_pct"}


def _visibles(row: dict) -> set:
    return {permiso for permiso, key in ROW_KEYS.items() if row.get(key) is not None}


@pytest.mark.parametrize("permiso", [COSTO, GANANCIA, MARKUP])
def test_each_permission_shows_only_its_figure_everywhere(conn, db, monkeypatch, permiso):
    _seed(db)
    c = _client(conn, monkeypatch, SIN_FIGURAS | {permiso})

    board = _get(c, canal="fuera")
    vendedores = _get(c, f"{URL}/vendedores", canal="fuera")
    nodos = _get(c, canal="fuera", group_by="group", dimension="marca")

    assert board["rows"] and all(_visibles(row) == {permiso} for row in board["rows"])
    assert all(_visibles(row) == {permiso} for row in [*vendedores["rows"], vendedores["total"]])
    assert nodos["rows"] and all(_visibles(row) <= {permiso} for row in nodos["rows"])
    kpis = board["kpis"]
    assert (kpis["total_gauss"]["value"] is not None) == (permiso == GANANCIA)
    assert (kpis["markup"]["value"] is not None) == (permiso == MARKUP)
    otro = kpis["fuera"]["otro_costo"]
    assert otro["costo"] in ("costo_d", "costo"), "the basis NAME is not a figure"
    assert ((otro["margin"] is not None), (otro["markup_pct"] is not None)) == (permiso == GANANCIA, permiso == MARKUP)


def test_all_three_is_the_profit_view_of_before(client, db):
    _seed(db)
    row = _get(client, canal="fuera")["rows"][0]
    assert _visibles(row) == {COSTO, GANANCIA, MARKUP}


@pytest.mark.parametrize(
    ("permisos", "sort", "falta"),
    [
        (SIN_FIGURAS | {COSTO, GANANCIA}, "markup", MARKUP),
        (SIN_FIGURAS | {COSTO, MARKUP}, "total_gauss", GANANCIA),
        (SIN_FIGURAS | {COSTO, MARKUP}, "ads_cost", GANANCIA),
    ],
)
def test_a_sort_by_a_hidden_figure_is_403_naming_its_permission(conn, db, monkeypatch, permisos, sort, falta):
    _seed(db)
    resp = _client(conn, monkeypatch, permisos).get(URL, params={"canal": "fuera", "sort": sort})
    assert resp.status_code == 403
    assert falta in resp.json()["detail"]


def test_the_falling_markup_alert_needs_ver_markup(conn, db, monkeypatch):
    _seed(db)
    c = _client(conn, monkeypatch, SIN_FIGURAS | {COSTO, GANANCIA})
    resp = c.get(URL, params={"canal": "fuera", "alerts": "margen_cayendo"})
    assert resp.status_code == 403
    assert MARKUP in resp.json()["detail"]


def test_a_hidden_list_keeps_its_shape_with_blank_items():
    from app.services.ml_daily_metrics import visibilidad as vis

    body = {"kpis": {"markup": {"value": 12.5, "series_markup_90d": [1.0, 2.0]}}, "costo": "costo_d"}
    assert vis.ocultar(body, vis.claves({MARKUP})) == {
        "kpis": {"markup": {"value": None, "series_markup_90d": [None, None]}},
        "costo": "costo_d",
    }


def test_the_csv_leaves_out_the_columns_of_a_missing_permission(conn, db, monkeypatch):
    _seed(db)
    resp = _client(conn, monkeypatch, SIN_FIGURAS | {COSTO, MARKUP}).get(f"{URL}/export", params={"canal": "fuera"})
    assert resp.status_code == 200, resp.text
    rows = list(csv.reader(io.StringIO(resp.text.lstrip("﻿")), delimiter=";"))
    header = rows[0]
    assert "Total Gauss" not in header and "Sell out pendientes" not in header and "Markup %" in header
    assert all(len(line) == len(header) for line in rows[1:])


def test_a_products_publications_in_todo_follow_the_figure_permissions(conn, db, monkeypatch):
    """canal=todo: the publications are ML's, but their figures are hidden like the board's "todo" rows (S3)."""
    from datetime import date

    from tests.services.ml_daily_metrics.test_board_canal_postgres import (
        MONITOR,
        _doc,
        _ml_sale,
        _monitor,
        _products,
        _pub,
    )

    _products(db)
    _pub(db, 9001, "MLA9001", MONITOR, 57997)
    _ml_sale(db, MONITOR, "MLA9001", date(2026, 9, 5), gross="200")
    _doc(db, date(2026, 9, 10), "1210", [_monitor()])
    path = f"{URL}/products/{MONITOR}/publications"

    sin_ganancia = _get(_client(conn, monkeypatch, SIN_FIGURAS | {COSTO, MARKUP}), path, canal="todo")["rows"]
    todas = _get(_client(conn, monkeypatch, PERMISOS), path, canal="todo")["rows"]

    assert [r["mla"] for r in sin_ganancia] == ["MLA9001"]
    assert sin_ganancia[0]["total_gauss"] is None and sin_ganancia[0]["markup_pct"] is not None
    assert todas[0]["total_gauss"] is not None
