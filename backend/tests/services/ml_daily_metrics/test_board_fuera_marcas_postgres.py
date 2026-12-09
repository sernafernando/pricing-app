"""metricas-fuera-ranking-marcas S1 (Daniela D1 "Variante: ranking por marcas"): Ventas por fuera's "Marcas" view
(`GET /ml-metricas/board/marcas`), read-only, on real Postgres, through the HTTP API.

One row per brand (`productos_erp.marca`) of the fuera lines the board keeps (period and every board filter), with the
same permissions and seller scope as the "Clientes" view: units and Venta net of returns, returns, purchases, customers
who bought it (consumidor final is no customer), its last sale, change vs the previous period and its top customers.
Cost, Total Gauss and markup only with their own por fuera permissions.
Every document, customer, product and amount here is INVENTED (the "Clientes" view's seed)."""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

import pytest

from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    FIGURAS_FUERA,
    NO_FUERA,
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
from tests.services.ml_daily_metrics.test_board_fuera_clientes_postgres import (  # noqa: F401 -- fixtures
    DOS,
    SEPTIEMBRE,
    _seed,
    mirror_tables,
)

pytestmark = pytest.mark.postgres

MARCAS = f"{URL}/marcas"


def _by_marca(body: dict) -> dict:
    return {row["marca"]: row for row in body["rows"]}


class TestMarcas:
    def test_one_row_per_brand_with_its_period_figures_biggest_first(self, client, db):
        _seed(db)
        body = _get(client, MARCAS, **SEPTIEMBRE)
        # MarcaUno: monitors to A (Sep 10), B (Sep 1 and 3) and a consumidor final (Sep 15).
        # MarcaDos: two books to A (Sep 20), one of them returned (Sep 22).
        assert [row["marca"] for row in body["rows"]] == ["MarcaUno", "MarcaDos"]
        uno, dos = body["rows"]
        assert (uno["unidades"], uno["ventas_sin_iva"], uno["ventas_con_iva"]) == (4, 4000.0, 4840.0)
        # Consumidor final buys but is no customer; its document is still a purchase.
        assert (uno["clientes"], uno["compras"]) == (2, 4)
        assert uno["ultima_venta"] == "2026-09-15"
        # 4000 vs August's 1000 (A's monitor).
        assert uno["variacion_pct"] == 300.0
        assert uno["top_clientes"] == ["CLIENTE B", "CLIENTE A"]
        # Net of the returned book; the credit note is no purchase and no sale day.
        assert (dos["unidades"], dos["ventas_sin_iva"], dos["ventas_con_iva"]) == (1, 2000.0, 4420.0 - 2210.0)
        assert (dos["devoluciones_unidades"], dos["devoluciones_importe"]) == (1, 2000.0)
        assert dos["devoluciones_importe_con_iva"] == 2210.0
        assert (dos["clientes"], dos["compras"], dos["ultima_venta"]) == (1, 1, "2026-09-20")
        assert dos["variacion_pct"] is None
        assert body["datos_desde"] == "2026-08-20"

    def test_profit_only_with_its_own_permissions(self, conn, db, monkeypatch, client):
        _seed(db)
        uno = _by_marca(_get(client, MARCAS, costo="costo", **SEPTIEMBRE))["MarcaUno"]
        assert (uno["costo"], uno["total_gauss"], uno["markup_pct"]) == (3200.0, 800.0, 25.0)
        hidden = _client(conn, monkeypatch, PERMISOS - FIGURAS_FUERA)
        for row in _get(hidden, MARCAS, **SEPTIEMBRE)["rows"]:
            assert row["ventas_sin_iva"] > 0
            assert "costo" not in row and "total_gauss" not in row and "markup_pct" not in row

    @pytest.mark.parametrize(
        ("permiso", "clave"),
        [
            ("ventas_fuera.ver_costo", "costo"),
            ("ventas_fuera.ver_ganancia", "total_gauss"),
            ("ventas_fuera.ver_markup", "markup_pct"),
        ],
    )
    def test_each_figure_permission_shows_only_its_figure(self, conn, db, monkeypatch, permiso, clave):
        _seed(db)
        c = _client(conn, monkeypatch, (PERMISOS - FIGURAS_FUERA) | {permiso})
        rows = _get(c, MARCAS, **SEPTIEMBRE)["rows"]
        assert rows
        for row in rows:
            assert {k for k in ("costo", "total_gauss", "markup_pct") if row.get(k) is not None} == {clave}

    def test_the_board_filters_narrow_it_like_the_page(self, client, db):
        _seed(db)
        assert list(_by_marca(_get(client, MARCAS, vendedores=DOS, **SEPTIEMBRE))) == ["MarcaDos"]
        rows = _by_marca(_get(client, MARCAS, marcas="MarcaUno", **SEPTIEMBRE))
        assert list(rows) == ["MarcaUno"] and rows["MarcaUno"]["unidades"] == 4

    def test_an_empty_period_has_no_rows(self, client, db):
        _seed(db)
        body = _get(client, MARCAS, canal="fuera", date_from="2026-07-01", date_to="2026-07-31")
        assert body["rows"] == []

    def test_fuera_permission_and_canal(self, conn, db, monkeypatch, client):
        _seed(db)
        assert _client(conn, monkeypatch, NO_FUERA).get(MARCAS, params=SEPTIEMBRE).status_code == 403
        assert client.get(MARCAS, params={**SEPTIEMBRE, "canal": "ml"}).status_code == 422
