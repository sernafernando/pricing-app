"""Auditoría de stock by canal (owner: "Todo/ML/Por fuera changes ONLY the sales columns (ventas 7d/30d, markup,
facturado, última venta, ageing, cobertura); stock and Valor stock are always the same. ML = ML sales (as today);
Por fuera = ventas por fuera INCLUDING Tienda Nube (everything that is not ML); Todo = sum of both").

`canal=ml` (the default) is the audit as it always was. `canal=fuera` reads the Métricas ML "Por fuera" Board by
product (`row_metrics.fuera_summed_sales`): a row's fuera sales are its product's, a variant's or pack's also on its
base row times its quantity, a product without publication included. `canal=todo` adds both reads on the same rows.
The permissions mirror the Métricas board's (`ml_metricas.PERMISOS_CANAL`, the seller scope).

Same invented world as `test_ml_publications_view_stock_audit`. The router tests hand-make the Board rows (ML by
publication, fuera by product); `TestFueraBoardRead` reads the real fuera Board on Postgres."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.ml_daily_metrics import board
from app.services.ml_publications.view import row_metrics, stock_audit
from app.services.sell_out.resumen import Remanente
from tests.costo_si_lista import costo_si_lista  # noqa: F401
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    EXPORT_URL,
    URL,
    auditor,
    board_row,
    no_split,
    started,
)
from tests.services.ml_daily_metrics.conftest import board_pg_engine  # noqa: F401
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401
    LIBRO,
    MONITOR,
    _doc,
    _libro,
    _monitor,
    _products,
    fuera_engine,
)
from tests.services.ml_daily_metrics.test_board_sell_in_out_postgres import CONSUMPTION_DDL
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.sell._schema import PRICING_CONSTANTS_TEMP, VENTAS_FUERA_ENVIOS_TEMP, VENTAS_FUERA_FIXES_TEMP

pytestmark = pytest.mark.usefixtures("costo_si_lista", "no_split")

METRICAS = "ml_metricas.ver"
FUERA = ("ventas_fuera.ver_metricas_pdf", "ventas_fuera.ver_todos_vendedores")
FUERA_FIGURAS = ("ventas_fuera.ver_ganancia", "ventas_fuera.ver_costo", "ventas_fuera.ver_markup")

ML_SALE = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
FUERA_SALE = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)

ML_FIGURES = {
    "MLA10": board_row("MLA10", d7=1, d30=2, gross=2000.0, tg=200.0, costo=1000.0, last_sale_at=ML_SALE),
    "MLA12": board_row("MLA12", d7=0, d30=1, gross=1500.0, tg=100.0, costo=1000.0),  # variant 101
    "MLA20": board_row("MLA20", d7=1, d30=2, gross=100.0, tg=10.0, costo=40.0),  # 2 packs of 10 mice
}
# The fuera Board's product rows, keyed by product id.
FUERA_FIGURES = {
    "100": board_row("100", d7=1, d30=4, gross=8000.0, tg=800.0, costo=7000.0, last_sale_at=FUERA_SALE),
    "101": board_row("101", d7=0, d30=1, gross=1000.0, tg=100.0, costo=900.0),  # variant 101 sold por fuera
    "110": board_row("110", d7=1, d30=2, gross=50.0, tg=5.0, costo=40.0),  # the pack of 10 mice
    "140": board_row("140", d7=1, d30=3, gross=300.0, tg=30.0, costo=200.0),  # no publication at all
}


@pytest.fixture()
def ml_board(monkeypatch) -> list[tuple]:
    seen: list[tuple] = []

    def fake(db, mlas, sell_in_out=False):
        seen.append((sorted(mlas), sell_in_out))
        return {mla: ML_FIGURES[mla] for mla in mlas if mla in ML_FIGURES}

    monkeypatch.setattr(stock_audit, "metrics_by_mla", fake)
    return seen


@pytest.fixture()
def fuera_board(monkeypatch) -> list[tuple]:
    """The fuera Board's product rows, summed one by one (`stock_audit.fuera_summed_from_rows`); records each read's
    products, sell out switch and seller scope."""
    seen: list[tuple] = []

    def fake(db, items, sell_in_out=False, alcance=None, **_):
        seen.append((sorted(items), sell_in_out, alcance))
        return {item: FUERA_FIGURES[item] for item in items if item in FUERA_FIGURES}

    monkeypatch.setattr(stock_audit, "fuera_metrics_by_product", fake)
    monkeypatch.setattr(stock_audit, "fuera_summed_sales", stock_audit.fuera_summed_from_rows)
    return seen


def get(client, headers, url: str = URL, **params):
    return client.get(url, headers=headers, params=params)


def body_of(client, headers, **params) -> dict:
    response = get(client, headers, **params)
    assert response.status_code == 200, response.text
    return response.json()


def by_product(body: dict) -> dict:
    return {row["product_item_id"]: row for row in body["rows"]}


def units(row: dict) -> tuple:
    v = row["ventas"]
    return v["unidades_7d"], v["unidades_30d"], v["facturado_30d"]


def without_sales(value):
    """The answer with every `ventas` dropped, at any depth: what no canal may change."""
    if isinstance(value, dict):
        return {key: without_sales(item) for key, item in value.items() if key != "ventas"}
    if isinstance(value, list):
        return [without_sales(item) for item in value]
    return value


@pytest.mark.postgres
class TestCanalMl:
    def test_canal_ml_is_the_audit_without_canal(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        """Rule 1: canal=ml answers exactly what the audit answered before canal existed, without a fuera read."""
        grant(db, rol_admin, METRICAS, *FUERA)
        plain = body_of(client, auditor)
        assert body_of(client, auditor, canal="ml") == plain
        assert units(by_product(plain)[100]) == (1, 3, 3500.0)
        assert fuera_board == []


@pytest.mark.postgres
class TestCanalFuera:
    def test_a_row_gets_only_its_fuera_sales_and_a_product_without_publication_too(
        self, client, auditor, db, rol_admin, ml_board, fuera_board
    ):
        """Rule 2: the sales columns are the fuera sales only; 140 has no publication and still gets its own."""
        grant(db, rol_admin, METRICAS, *FUERA)
        rows = by_product(body_of(client, auditor, canal="fuera"))
        # own 4 + variant 101's 1 x 1; facturado 8000 + 1000
        assert units(rows[100]) == (1, 5, 9000.0)
        assert rows[100]["ventas"]["ultima_venta"].startswith("2026-12-10")
        assert units(rows[100]["variantes"][0]) == (0, 1, 1000.0)
        assert units(rows[140]) == (1, 3, 300.0)
        assert ml_board == []
        # every row's product and variant, without seller scope (ver_todos_vendedores), no sell out without ganancia
        assert fuera_board[0][1:] == (False, None)
        assert {"100", "101", "110", "111", "130", "140"} <= set(fuera_board[0][0])

    def test_a_variant_or_pack_lands_on_its_base_row_times_its_quantity(
        self, client, auditor, db, rol_admin, ml_board, fuera_board
    ):
        """Rule 6: 2 packs of 10 mice sold por fuera are 20 mice on the mouse's row, 2 on the pack's own."""
        grant(db, rol_admin, METRICAS, *FUERA)
        mouse = by_product(body_of(client, auditor, canal="fuera"))[111]
        assert units(mouse) == (10, 20, 50.0)
        assert units(mouse["variantes"][0]) == (1, 2, 50.0)
        assert mouse["ventas"]["vendidas_30d"] == 20  # the coverage reads the same fuera units

    def test_without_ver_metricas_pdf_it_is_403(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        """Rule 5: canal=fuera and canal=todo need `ventas_fuera.ver_metricas_pdf`, as the Métricas board."""
        grant(db, rol_admin, METRICAS, "ventas_fuera.ver_todos_vendedores")
        for canal in ("fuera", "todo"):
            for url in (URL, EXPORT_URL):
                response = get(client, auditor, url, canal=canal)
                assert response.status_code == 403, (canal, url)
                assert "ventas_fuera.ver_metricas_pdf" in response.text
        assert fuera_board == []

    def test_todo_also_needs_ml_metricas_ver(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        """Rule 5 (todo = both canales' permissions): fuera alone opens canal=fuera, never canal=todo."""
        grant(db, rol_admin, *FUERA)
        assert get(client, auditor, canal="fuera").status_code == 200
        response = get(client, auditor, canal="todo")
        assert response.status_code == 403
        assert METRICAS in response.text

    def test_without_every_seller_nor_a_linked_seller_it_is_403(
        self, client, auditor, db, rol_admin, ml_board, fuera_board
    ):
        """The board's seller scope: without `ver_todos_vendedores` only one's own GBP seller, 403 without one."""
        grant(db, rol_admin, METRICAS, "ventas_fuera.ver_metricas_pdf")
        response = get(client, auditor, canal="fuera")
        assert response.status_code == 403
        assert fuera_board == []

    def test_the_fuera_margin_follows_the_board_profit_view(
        self, client, auditor, db, rol_admin, ml_board, fuera_board
    ):
        """The profit figures of canal=fuera need the board's fuera profit view (every fuera figure) on top of the
        audit's own (`ml_metricas.ver_ganancia`)."""
        grant(db, rol_admin, METRICAS, "ml_metricas.ver_ganancia", *FUERA)
        body = body_of(client, auditor, canal="fuera")
        assert (body["can_see_sales"], body["can_see_margin"]) == (True, False)
        assert "total_gauss_30d" not in by_product(body)[100]["ventas"]
        grant(db, rol_admin, *FUERA_FIGURAS)
        body = body_of(client, auditor, canal="fuera")
        assert (body["can_see_sales"], body["can_see_margin"]) == (True, True)
        assert by_product(body)[100]["ventas"]["total_gauss_30d"] == 900.0
        assert fuera_board[-1][1] is True  # sell out read with the profit view

    def test_the_export_reads_the_canal(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        grant(db, rol_admin, METRICAS, *FUERA)
        assert get(client, auditor, EXPORT_URL, canal="fuera").status_code == 200
        assert len(fuera_board) == 1 and ml_board == []

    def test_the_export_says_when_its_facturado_has_no_vat(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        grant(db, rol_admin, METRICAS, *FUERA)

        def facturado(**params):
            content = get(client, auditor, EXPORT_URL, canal="fuera", **params).content
            return [h for h in next(load_workbook(BytesIO(content)).active.values) if h.startswith("Facturado")]

        assert facturado() == ["Facturado 30D"]
        assert facturado(con_iva=False) == ["Facturado 30D sin IVA"]


@pytest.mark.postgres
class TestCanalTodo:
    def test_ml_and_fuera_add_up_on_the_same_row(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        """Rule 3: units and facturado summed; última venta the latest of both."""
        grant(db, rol_admin, METRICAS, *FUERA)
        rows = by_product(body_of(client, auditor, canal="todo"))
        # ML 3 (1 + variant 1) + fuera 5; 3500 + 9000
        assert units(rows[100]) == (2, 8, 12500.0)
        assert rows[100]["ventas"]["ultima_venta"].startswith("2026-12-10")
        assert units(rows[111]) == (20, 40, 150.0)
        assert units(rows[140]) == (1, 3, 300.0)
        assert len(ml_board) == 1 and len(fuera_board) == 1

    def test_the_latest_sale_is_mls_when_it_is_later(
        self, client, auditor, db, rol_admin, ml_board, fuera_board, monkeypatch
    ):
        monkeypatch.setitem(
            FUERA_FIGURES,
            "100",
            board_row(
                "100",
                d7=0,
                d30=1,
                gross=10.0,
                tg=1.0,
                costo=5.0,
                last_sale_at=datetime(2026, 11, 2, tzinfo=timezone.utc),
            ),
        )
        grant(db, rol_admin, METRICAS, *FUERA)
        rows = by_product(body_of(client, auditor, canal="todo"))
        assert rows[100]["ventas"]["ultima_venta"].startswith("2026-12-01")


@pytest.mark.postgres
class TestStockNeverChanges:
    def test_stock_values_and_kpis_are_the_same_on_every_canal(
        self, client, auditor, db, rol_admin, ml_board, fuera_board
    ):
        """Rule 4: stock, Valor stock and the KPIs erp / full / total are the same whatever the canal."""
        grant(db, rol_admin, METRICAS, *FUERA)
        bodies = {canal: body_of(client, auditor, canal=canal) for canal in ("ml", "fuera", "todo")}
        assert without_sales(bodies["fuera"]) == without_sales(bodies["ml"])
        assert without_sales(bodies["todo"]) == without_sales(bodies["ml"])
        assert bodies["fuera"]["kpis"] == bodies["ml"]["kpis"] == bodies["todo"]["kpis"]
        assert {"erp", "full", "total"} <= set(bodies["ml"]["kpis"])
        # and the sales did change
        assert units(by_product(bodies["fuera"])[100]) != units(by_product(bodies["ml"])[100])


@pytest.mark.postgres
class TestUnknownCanal:
    def test_an_unknown_canal_is_422(self, client, auditor, db, rol_admin, ml_board, fuera_board):
        """Rule 7."""
        grant(db, rol_admin, METRICAS, *FUERA)
        for url in (URL, EXPORT_URL):
            response = get(client, auditor, url, canal="tn")
            assert response.status_code == 422, url
            assert "canal" in response.text


# --- The real fuera Board read (`row_metrics.fuera_summed_sales`) -----------------------------------------------------

NOW = datetime(2026, 9, 30, 18, 0, tzinfo=timezone.utc)  # the period: 2026-09-01..30


@pytest.fixture()
def fuera_db(fuera_engine, monkeypatch):
    monkeypatch.setattr(settings, "ML_USER_ID", 999)
    monkeypatch.setattr(settings, "METRICAS_SALE_LINES_ENABLED", False)
    monkeypatch.setattr(board, "now_utc", lambda: NOW)
    monkeypatch.setattr(board, "remanentes", lambda *args, **kwargs: Remanente(Decimal("0"), 0, 0))
    connection = fuera_engine.connect()
    transaction = connection.begin()
    connection.execute(text(CONSUMPTION_DDL))
    connection.execute(text(PRICING_CONSTANTS_TEMP))
    connection.execute(text(VENTAS_FUERA_ENVIOS_TEMP))
    connection.execute(text(VENTAS_FUERA_FIXES_TEMP))
    session = Session(bind=connection, autoflush=False)
    _products(session)
    _doc(session, date(2026, 9, 10), "4840", [_monitor("2000", "1600", cantidad="2")])
    _doc(session, date(2026, 9, 25), "2210", [_libro("2000", "1500")])
    _doc(session, date(2026, 8, 1), "1210", [_monitor("1000", "800")])  # before the window
    yield session
    session.close()
    transaction.rollback()
    connection.close()


M, L = str(MONITOR), str(LIBRO)
MEMBERS = [
    ("a", M, Decimal(1)),
    ("a", L, Decimal(2)),  # a pack's product on its base row, in base units
    ("b", L, Decimal(1)),
    ("c", "999999", Decimal(1)),  # no fuera sale: absent
]


@pytest.mark.postgres
class TestFueraBoardRead:
    def test_the_sql_sums_are_the_product_rows_added_one_by_one(self, fuera_db):
        sql = row_metrics.fuera_summed_sales(fuera_db, MEMBERS)
        rows = stock_audit.fuera_summed_from_rows(fuera_db, MEMBERS, False, None)
        assert set(sql.sums) == set(rows.sums) == {"a", "b"}
        for key in sql.sums:
            for name in ("units_7d", "units_30d", "gross", "tg", "costo", "last_sale_at"):
                assert sql.sums[key][name] == rows.sums[key][name], (key, name)
        assert sql.found == rows.found == {M, L}
        assert sql.series == rows.series
        assert sql.splits == {}  # no Full por fuera: every unit is ERP
        # 2 monitors + 2 x 1 book; the window leaves August out
        assert sql.sums["a"]["units_30d"] == 4
        assert sql.sums["b"]["units_30d"] == 1
        assert sql.sums["b"]["units_7d"] == 1

    def test_the_seller_scope_narrows_the_lines(self, fuera_db):
        assert row_metrics.fuera_summed_sales(fuera_db, MEMBERS, alcance=("NADIE",)).sums == {}

    def test_por_fuera_includes_the_tienda_nube_sales(self, fuera_db):
        """Owner (S1): "Por fuera includes Tienda Nube". A Tienda Nube sale is a por fuera document whose sale condition
        is Tienda Nube: it counts in the audit's por fuera sales like any other."""
        before = row_metrics.fuera_summed_sales(fuera_db, MEMBERS).sums["a"]["units_30d"]
        _doc(fuera_db, date(2026, 9, 28), "1000", [_monitor("1000", "800")], condicion="06-Tienda Nube")
        after = row_metrics.fuera_summed_sales(fuera_db, MEMBERS).sums["a"]
        assert after["units_30d"] == before + 1
        assert after["units_7d"] >= 1

    def test_the_cost_the_company_the_seller_and_the_vat_of_metricas(self, fuera_db):
        """auditoria-resto-metricas: the table's por fuera figures follow the filters the KPIs do."""

        def read(**view):
            view = row_metrics.FueraView(**view)
            sql = row_metrics.fuera_summed_sales(fuera_db, MEMBERS, view=view)
            rows = stock_audit.fuera_summed_from_rows(fuera_db, MEMBERS, False, None, view=view)
            for key in set(sql.sums) | set(rows.sums):
                for name in ("units_30d", "gross", "tg", "costo"):
                    assert sql.sums[key][name] == rows.sums[key][name], (key, name)
            return sql.sums.get("a")

        default = read()
        assert read(costo="costo")["costo"] < default["costo"]  # Precio Costo, without Costo D
        assert read(con_iva=False)["gross"] < default["gross"]
        assert read(con_iva=False)["tg"] == default["tg"]
        assert read(empresas=("NINGUNA",)) is None and read(vendedores=("NADIE",)) is None

    def test_solo_con_ventas_por_fuera_and_what_the_board_has_no_row_for(self, fuera_db):
        from tests.services.ml_publications.conftest import COSTO_SI_READER_DDL

        for ddl in COSTO_SI_READER_DDL:  # the ERP's items: the PCs' bases have no catalog row
            fuera_db.execute(text(ddl))
        fuera_db.execute(
            text(
                "ALTER TABLE productos_erp ADD COLUMN IF NOT EXISTS costo double precision, "
                "ADD COLUMN IF NOT EXISTS moneda_costo varchar(3)"
            )
        )
        first, last = date(2026, 9, 1), date(2026, 9, 30)
        asked = dict(date_from=first, date_to=last, canal="fuera")
        sold = stock_audit.passing_products(fuera_db, board.BoardFilter(**asked, solo_con_ventas=True), None)
        assert sold == {MONITOR, LIBRO}
        fuera_db.execute(
            text("INSERT INTO productos_erp (item_id, codigo, descripcion, stock) VALUES (9, 'X', 'X', 1)")
        )
        assert 9 in stock_audit.passing_products(
            fuera_db, board.BoardFilter(**asked, ageing_exclude=("over_60",)), None
        )
        assert 9 not in stock_audit.passing_products(fuera_db, board.BoardFilter(**asked, ageing=("over_60",)), None)
        nobody = board.BoardFilter(**asked, solo_con_ventas=True, vendedores=("NADIE",))
        assert stock_audit.passing_products(fuera_db, nobody, None) == frozenset()
