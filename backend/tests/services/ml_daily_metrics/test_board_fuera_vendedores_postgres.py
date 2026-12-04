"""vpf-vendedores-multi (L1, L2): Ventas por fuera's "Resumen por vendedor" (`GET /ml-metricas/board/vendedores`) and the
vendedor filter taking several names, on real Postgres, through the HTTP API.

One row per salesperson of the fuera lines the board keeps (period and every board filter): operaciones, unidades,
clientes (distinct; the total counts a customer once, never the sum), Venta sin and con IVA, and the profit figures on
the board's `costo` basis through the board's own line cost (owner L8: Costo D SI = precio_costo x 1.065 by default,
or precio_costo). The total row is the board's totals for the same filters.
Every document, customer, product and amount here is INVENTED."""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

from datetime import date

import pytest

from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    NO_FUERA,
    FIGURAS_FUERA,
    PERMISOS,
    URL,
    _client,
    _doc,
    _env,
    _get,
    _libro,
    _monitor,
    _products,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres

RESUMEN = f"{URL}/vendedores"
UNO, DOS = "Vendedor Uno", "Vendedor Dos"


def _seed(db) -> None:
    """Vendedor Uno: two documents to customer 100 (a monitor, then two books). Vendedor Dos: one to customer 100 too
    and one to customer 200."""
    _products(db)
    _doc(db, date(2026, 9, 10), "1210", [_monitor("1000", "800")], cliente="CLIENTE A", cliente_codigo="100")
    _doc(
        db,
        date(2026, 9, 12),
        "4420",
        [_libro("2000", "1500"), _libro("2000", "1500")],
        cliente="CLIENTE A",
        cliente_codigo="100",
    )
    _doc(
        db, date(2026, 9, 14), "605", [_monitor("500", "400")], vendedor=DOS, cliente="CLIENTE A", cliente_codigo="100"
    )
    _doc(
        db, date(2026, 9, 15), "2210", [_libro("2000", "1000")], vendedor=DOS, cliente="CLIENTE B", cliente_codigo="200"
    )


def _by_name(body: dict) -> dict:
    return {row["vendedor"]: row for row in body["rows"]}


class TestResumenPorVendedor:
    def test_one_row_per_vendedor_with_the_page_metrics_on_costo_si(self, client, db):
        _seed(db)
        body = _get(client, RESUMEN, canal="fuera")
        rows = _by_name(body)
        assert set(rows) == {UNO, DOS}
        uno = rows[UNO]
        assert (uno["operaciones"], uno["unidades"], uno["clientes"]) == (2, 3, 1)
        assert uno["ventas_sin_iva"] == 5000.0
        assert uno["ventas_con_iva"] == 1210.0 + 4420.0
        # The board's default basis: Costo D SI = precio_costo x 1.065.
        assert uno["costo"] == 4047.0
        assert uno["total_gauss"] == 953.0
        assert uno["markup_pct"] == round(953 / 4047 * 100, 1)  # the board rounds percentage points to 0.1
        dos = rows[DOS]
        assert (dos["operaciones"], dos["unidades"], dos["clientes"]) == (2, 2, 2)
        assert (dos["ventas_sin_iva"], dos["costo"], dos["total_gauss"]) == (2500.0, 1491.0, 1009.0)
        # costo=costo: precio_costo as it is.
        uno = _by_name(_get(client, RESUMEN, canal="fuera", costo="costo"))[UNO]
        assert (uno["costo"], uno["total_gauss"]) == (3800.0, 1200.0)

    def test_the_total_row_is_the_page_totals_and_counts_a_customer_once(self, client, db):
        _seed(db)
        body = _get(client, RESUMEN, canal="fuera")
        total = body["total"]
        assert total["vendedor"] is None
        # Customer 100 bought from both: 2 customers overall, not 1 + 2.
        assert total["clientes"] == 2
        assert (total["operaciones"], total["unidades"]) == (4, 5)
        assert (total["ventas_sin_iva"], total["costo"], total["total_gauss"]) == (7500.0, 5538.0, 1962.0)
        kpis = _get(client, canal="fuera")["kpis"]
        assert total["ventas_con_iva"] == kpis["gross"]["value"]
        assert total["unidades"] == kpis["units"]["value"]
        assert total["operaciones"] == kpis["operations"]["value"]

    @pytest.mark.parametrize("costo", ["costo_d", "costo"])
    @pytest.mark.parametrize("filters", [{}, {"marcas": "MarcaDos"}, {"vendedores": f"{UNO},{DOS}"}])
    def test_the_total_row_equals_the_board_totals_on_each_cost_basis(self, client, db, costo, filters):
        """Owner L8: the summary computes cost, Total Gauss and markup through the board's own line cost, so its total
        is the board's for the same filters and `costo`."""
        _seed(db)
        params = {"canal": "fuera", "costo": costo, **filters}
        total = _get(client, RESUMEN, **params)["total"]
        kpis = _get(client, **params)["kpis"]
        assert total["ventas_con_iva"] == kpis["gross"]["value"]
        assert total["unidades"] == kpis["units"]["value"]
        assert total["operaciones"] == kpis["operations"]["value"]
        assert total["total_gauss"] == kpis["total_gauss"]["value"]
        assert total["markup_pct"] == kpis["markup"]["value"]

    def test_the_board_filters_narrow_it_like_the_page(self, client, db):
        _seed(db)
        # A product filter keeps only the books' lines.
        rows = _by_name(_get(client, RESUMEN, canal="fuera", marcas="MarcaDos"))
        assert (rows[UNO]["unidades"], rows[UNO]["ventas_sin_iva"]) == (2, 4000.0)
        assert (rows[DOS]["unidades"], rows[DOS]["clientes"]) == (1, 1)
        # The period.
        assert (
            _get(client, RESUMEN, canal="fuera", date_from="2026-09-13", date_to="2026-09-30")["total"]["operaciones"]
            == 2
        )
        # One vendedor, or several (CSV).
        assert set(_by_name(_get(client, RESUMEN, canal="fuera", vendedores=DOS))) == {DOS}
        both = _get(client, RESUMEN, canal="fuera", vendedores=f"{UNO},{DOS}")
        assert set(_by_name(both)) == {UNO, DOS} and both["total"]["clientes"] == 2

    def test_a_customer_without_code_is_its_name_and_consumidor_final_is_not_a_customer(self, client, db):
        _products(db)
        _doc(db, date(2026, 9, 10), "1210", [_monitor("1000", "800")], cliente="Cliente Sin Codigo ")
        _doc(db, date(2026, 9, 11), "1210", [_monitor("1000", "800")], cliente="CLIENTE SIN CODIGO")
        _doc(db, date(2026, 9, 12), "1210", [_monitor("1000", "800")], cliente="CONSUMIDOR FINAL", cliente_codigo="1")
        _doc(db, date(2026, 9, 13), "1210", [_monitor("1000", "800")], cliente="Consumidor Final", cliente_codigo="1")
        row = _by_name(_get(client, RESUMEN, canal="fuera"))["Vendedor Uno"]
        assert (row["clientes"], row["consumidor_final_operaciones"], row["operaciones"]) == (1, 2, 4)

    def test_without_the_profit_view_the_cost_and_margin_are_hidden(self, conn, db, monkeypatch):
        _seed(db)
        body = _get(_client(conn, monkeypatch, PERMISOS - FIGURAS_FUERA), RESUMEN, canal="fuera")
        for row in [*body["rows"], body["total"]]:
            assert row["ventas_sin_iva"] > 0
            assert row["costo"] is None and row["total_gauss"] is None and row["markup_pct"] is None

    def test_fuera_permission_and_canal(self, conn, db, monkeypatch, client):
        _seed(db)
        assert _client(conn, monkeypatch, NO_FUERA).get(RESUMEN, params={"canal": "fuera"}).status_code == 403
        assert client.get(RESUMEN, params={"canal": "ml"}).status_code == 422


def test_the_board_takes_several_vendedores_and_one_still_works(client, db):
    """The filter's contract: one name (as before) or a CSV of several."""
    _seed(db)
    assert _get(client, canal="fuera", vendedores=UNO)["kpis"]["gross"]["value"] == 5630.0
    assert _get(client, canal="fuera", vendedores=f"{UNO},{DOS}")["kpis"]["gross"]["value"] == 5630.0 + 605.0 + 2210.0
