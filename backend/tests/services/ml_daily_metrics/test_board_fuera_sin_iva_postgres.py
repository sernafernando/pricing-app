# ruff: noqa: F811 -- the imported pytest fixtures are test parameters
"""metricas-fuera-iva (B): the Por fuera board also answers its Venta WITHOUT VAT, so the screen can show it by default.

Owner, verbatim: "métricas por fuera, debe verse por default los precios sin IVA y con un botón ponerlos con IVA, pero
la vista default debe verse sin IVA." The sin IVA Venta of a fuera line is its `precio` (the PDF's line total without
VAT): additive fields next to the con IVA ones, which keep their meaning -- `rows[].gross_sin_iva` and `kpis.sin_iva`
(`gross` with its delta and daily series, `ticket`, `sin_producto_monto`). Only with canal=fuera: ML has no sin IVA
Venta, so canal=todo and canal=ml answer as before. Total Gauss, costs and markup never change (always sin IVA).

Same seeded schema and helpers as `test_board_canal_postgres` (every document, product and amount INVENTED; "today"
is 2026-09-30, the default period 2026-09-01..30)."""

from __future__ import annotations

import csv
import io
import json
from datetime import date

import pytest

from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    CABLE,
    MONITOR,
    URL,
    Ln,
    _doc,
    _env,
    _get,
    _libro,
    _ml_sale,
    _monitor,
    _products,
    _rows,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres


def _seed(db) -> None:
    """Monitor (21%): 2 x 1000 on 09-10; Libro (10.5%): 2000 on 09-12; a cable without product (derived 21%) and a
    freight whose derived rate is no legal AR rate (its con IVA Venta unknown) on 09-12; the comparison period (August)
    sells one Monitor at 500."""
    _products(db)
    _doc(db, date(2026, 9, 10), "2420", [_monitor("2000", "1600", cantidad="2")])
    _doc(db, date(2026, 9, 12), "2210", [_libro("2000", "1500")])
    _doc(db, date(2026, 9, 12), "363", [Ln("300", "150", codigo=CABLE, articulo="Cable Ejemplo")])
    _doc(db, date(2026, 9, 12), "1000", [Ln("700", "0", articulo="Flete Ejemplo")])
    _doc(db, date(2026, 8, 20), "605", [_monitor("500", "400")])


class TestRows:
    def test_each_row_carries_its_venta_without_vat_next_to_the_one_with_vat(self, client, db):
        _seed(db)

        rows = _rows(_get(client, canal="fuera"))

        assert {title: (row["gross"], row["gross_sin_iva"]) for title, row in rows.items()} == {
            "Monitor Ejemplo 24": (2420.0, 2000.0),
            "Libro Ejemplo": (2210.0, 2000.0),
            "Cable Ejemplo": (363.0, 300.0),
            # Its con IVA Venta is unknown (no legal rate to derive): the sin IVA one is known, it is the precio.
            "Flete Ejemplo": (0.0, 700.0),
        }

    def test_total_gauss_costs_and_markup_are_the_same_figures_as_before(self, client, db):
        """Calculations stay without VAT: the new field changes none of them (Monitor: 2000 - 1600 x 1.065)."""
        _seed(db)

        monitor = _rows(_get(client, canal="fuera"))["Monitor Ejemplo 24"]

        assert (monitor["total_gauss"], monitor["markup_pct"], monitor["costo"]) == (296.0, 17.4, 1704.0)

    def test_sort_by_the_venta_without_vat(self, client, db):
        """sort=gross_sin_iva orders by the figure the column shows by default: Monitor (21%) sells more con IVA than
        Libro (10.5%), Libro more sin IVA."""
        _products(db)
        _doc(db, date(2026, 9, 10), "1270.50", [_monitor("1050", "800")])
        _doc(db, date(2026, 9, 11), "1215.50", [_libro("1100", "900")])

        by_gross = [r["title"] for r in _get(client, canal="fuera", sort="gross", sort_dir="desc")["rows"]]
        by_net = [r["title"] for r in _get(client, canal="fuera", sort="gross_sin_iva", sort_dir="desc")["rows"]]

        assert by_gross == ["Monitor Ejemplo 24", "Libro Ejemplo"]
        assert by_net == ["Libro Ejemplo", "Monitor Ejemplo 24"]
        asc = [r["title"] for r in _get(client, canal="fuera", sort="gross_sin_iva", sort_dir="asc")["rows"]]
        assert asc == ["Monitor Ejemplo 24", "Libro Ejemplo"]

    def test_the_group_view_and_its_nodes_sum_the_venta_without_vat(self, client, db):
        _seed(db)

        grouped = _get(client, canal="fuera", group_by="group", dimension="marca")
        nodes = _get(client, f"{URL}/group-nodes", canal="fuera", dimension="marca", path=json.dumps(["MARCAUNO"]))

        by_brand = {row["title"]: row["gross_sin_iva"] for row in grouped["rows"]}
        assert by_brand["MarcaUno"] == 2000.0
        assert by_brand["MarcaDos"] == 2000.0
        assert [(row["title"], row["gross_sin_iva"]) for row in nodes["rows"]] == [("Cat", 2000.0)]

    @pytest.mark.parametrize("sort", ["operations", "gross_sin_iva", "units", "total_gauss", "markup"])
    def test_the_brand_ranking_answers_every_figure_whatever_the_order(self, client, db, sort):
        """Owner 28/12: every figure at once, the control only orders. A brand's sales are its documents."""
        _seed(db)

        ranking = _get(client, f"{URL}/ranking-marcas", canal="fuera", sort=sort, sort_dir="desc")

        figures = ("operations", "units", "gross", "gross_sin_iva", "total_gauss", "markup_pct")
        rows = {row["title"]: tuple(row[name] for name in figures) for row in ranking["rows"]}
        assert rows["MarcaUno"] == (1, 2, 2420.0, 2000.0, 296.0, 17.4)
        assert rows["MarcaDos"][:4] == (1, 1, 2210.0, 2000.0)


class TestKpis:
    def test_the_strip_answers_facturado_and_ticket_without_vat(self, client, db):
        """kpis.sin_iva.gross: 2000 + 2000 + 300 + 700 = 5000 against 500 in August (+900%); 4 documents -> ticket
        1250. The con IVA KPI keeps its figure: 2420 + 2210 + 363 (the freight's is unknown)."""
        _seed(db)

        kpis = _get(client, canal="fuera")["kpis"]

        assert kpis["gross"]["value"] == 4993.0
        assert kpis["sin_iva"]["gross"]["value"] == 5000.0
        assert kpis["sin_iva"]["gross"]["delta_pct"] == 900.0
        assert kpis["sin_iva"]["ticket"]["value"] == 1250.0
        assert kpis["total_gauss"]["value"] == 296.0 + 2000 - 1597.5 + 300 - 159.75

    def test_the_daily_series_without_vat(self, client, db):
        """The chart's series: one entry per day from date_from, like `kpis.gross.series`."""
        _seed(db)

        kpis = _get(client, canal="fuera")["kpis"]

        series = kpis["sin_iva"]["gross"]["series"]
        assert len(series) == len(kpis["gross"]["series"]) == 30
        assert (series[9], series[11]) == (2000.0, 3000.0)
        assert sum(series) == 5000.0
        assert kpis["gross"]["series"][11] == 2573.0

    def test_the_sin_producto_lines_amount_without_vat(self, client, db):
        _seed(db)

        kpis = _get(client, canal="fuera")["kpis"]

        assert kpis["fuera"]["sin_producto"] == {"lineas": 2, "monto": 363.0}
        assert kpis["sin_iva"]["sin_producto_monto"] == 1000.0

    def test_filters_narrow_the_figures_without_vat_like_the_others(self, client, db):
        _seed(db)

        kpis = _get(client, canal="fuera", marcas="MarcaDos")["kpis"]

        assert kpis["sin_iva"]["gross"]["value"] == 2000.0
        assert kpis["sin_iva"]["sin_producto_monto"] == 0.0


class TestOtherChannels:
    def test_todo_answers_no_figure_without_vat(self, client, db):
        """ML has no Venta without VAT: canal=todo keeps the figures it had, with no sin IVA field."""
        _seed(db)
        _ml_sale(db, MONITOR, "MLA9001", date(2026, 9, 5))

        body = _get(client, canal="todo")

        assert "sin_iva" not in body["kpis"]
        assert all("gross_sin_iva" not in row for row in body["rows"])

    def test_sort_by_the_venta_without_vat_is_422_outside_por_fuera(self, client, db):
        for canal in ("ml", "todo"):
            resp = client.get(URL, params={"canal": canal, "sort": "gross_sin_iva"})

            assert resp.status_code == 422, canal
            assert "gross_sin_iva" in resp.text


def _csv(client, **params) -> list:
    resp = client.get(f"{URL}/export", params=params)
    assert resp.status_code == 200, resp.text
    return list(csv.reader(io.StringIO(resp.text.lstrip("\ufeff")), delimiter=";"))


def _column(lines: list, header: str) -> dict:
    """{first cell: the cell under `header`} of every data line."""
    at = lines[0].index(header)
    return {line[0]: line[at] for line in lines[1:]}


class TestExport:
    """Orchestrator decision on #2432: "The CSV must match the screen. The Por fuera export is sin IVA by default and
    con IVA when the user's 'Con IVA' switch is on. The header names which one, e.g. 'Facturado sin IVA' / 'Facturado
    con IVA'." The screen passes its switch as `con_iva`."""

    @pytest.mark.parametrize("extra", [{}, {"group_by": "group", "dimension": "marca"}])
    def test_by_default_the_facturado_column_is_the_venta_without_vat_and_says_so(self, client, db, extra):
        _seed(db)

        lines = _csv(client, canal="fuera", **extra)

        assert "Facturado" not in lines[0] and "Facturado con IVA" not in lines[0]
        by_title = {line[lines[0].index("Producto")]: line[lines[0].index("Facturado sin IVA")] for line in lines[1:]}
        assert by_title == {
            "Monitor Ejemplo 24": "2000,00",
            "Libro Ejemplo": "2000,00",
            "Cable Ejemplo": "300,00",
            "Flete Ejemplo": "700,00",
        }

    def test_con_iva_writes_the_venta_with_vat_and_says_so(self, client, db):
        _seed(db)

        lines = _csv(client, canal="fuera", con_iva="true")

        assert "Facturado sin IVA" not in lines[0]
        assert _column(lines, "Facturado con IVA") == {
            "Monitor Ejemplo 24": "2420,00",
            "Libro Ejemplo": "2210,00",
            "Cable Ejemplo": "363,00",
            "Flete Ejemplo": "0,00",
        }

    def test_total_gauss_and_markup_are_the_same_with_or_without_vat(self, client, db):
        _seed(db)

        sin, con = _csv(client, canal="fuera"), _csv(client, canal="fuera", con_iva="true")

        assert _csv(client, canal="fuera", con_iva="false") == sin

        for header in ("Total Gauss", "Markup %", "Markup anterior %", "Variación pp", "Unidades"):
            assert _column(sin, header) == _column(con, header), header
        assert _column(sin, "Total Gauss")["Monitor Ejemplo 24"] == "296,00"

    def test_todo_writes_the_facturado_of_always(self, client, db):
        """canal=todo stays as it is (ML has no Venta without VAT): "Facturado", con IVA, whatever the flag."""
        _seed(db)

        for flag in ({}, {"con_iva": "false"}, {"con_iva": "true"}):
            lines = _csv(client, canal="todo", **flag)

            assert _column(lines, "Facturado")["Monitor Ejemplo 24"] == "2420,00", flag


class TestCreditNotes:
    """Verifier regression probe on #2432: a credit note's (negative) precio subtracts from the Venta without VAT, in
    the row, the strip, its day of the series and the CSV."""

    def test_a_credit_note_subtracts_its_precio_from_the_venta_without_vat(self, client, db):
        _products(db)
        _doc(db, date(2026, 9, 10), "2420", [_monitor("2000", "1600", cantidad="2")])
        _doc(db, date(2026, 9, 11), "-1210", [_monitor("-1000", "-800", cantidad="-1")], tipo="Nc")

        body = _get(client, canal="fuera")

        assert _rows(body)["Monitor Ejemplo 24"]["gross_sin_iva"] == 1000.0
        assert body["kpis"]["sin_iva"]["gross"]["value"] == 1000.0
        assert body["kpis"]["sin_iva"]["gross"]["series"][10] == -1000.0
        lines = _csv(client, canal="fuera")
        assert _column(lines, "Facturado sin IVA")["Monitor Ejemplo 24"] == "1000,00"


class TestGroupSorts:
    """Review advisory on #2432 (R3-group-sort-net-untested): Por fuera asks sort=gross_sin_iva by default, also for
    the "Agrupado" view and for the nodes it opens. Monitor (MarcaUno) sells more con IVA, Libro (MarcaDos) more sin
    IVA; both sit in subcategoría 1 of "Cat"."""

    @staticmethod
    def _seed_sorts(db) -> None:
        _products(db)
        _doc(db, date(2026, 9, 10), "1270.50", [_monitor("1050", "800")])
        _doc(db, date(2026, 9, 11), "1215.50", [_libro("1100", "900")])

    @pytest.mark.parametrize(
        ("sort", "sort_dir", "expected"),
        [
            ("gross_sin_iva", "desc", ["MarcaDos", "MarcaUno"]),
            ("gross_sin_iva", "asc", ["MarcaUno", "MarcaDos"]),
            ("gross", "desc", ["MarcaUno", "MarcaDos"]),
        ],
    )
    def test_the_group_view_sorts_by_the_venta_without_vat(self, client, db, sort, sort_dir, expected):
        self._seed_sorts(db)

        body = _get(client, canal="fuera", group_by="group", dimension="marca", sort=sort, sort_dir=sort_dir)

        assert [row["title"] for row in body["rows"]] == expected

    @pytest.mark.parametrize(
        ("sort", "sort_dir", "expected"),
        [
            ("gross_sin_iva", "desc", ["Libro Ejemplo", "Monitor Ejemplo 24"]),
            ("gross_sin_iva", "asc", ["Monitor Ejemplo 24", "Libro Ejemplo"]),
            ("gross", "desc", ["Monitor Ejemplo 24", "Libro Ejemplo"]),
        ],
    )
    def test_the_nodes_it_opens_sort_by_the_venta_without_vat(self, client, db, sort, sort_dir, expected):
        self._seed_sorts(db)

        body = _get(
            client,
            f"{URL}/group-nodes",
            canal="fuera",
            dimension="subcategoria",
            path=json.dumps(["1|CAT"]),
            sort=sort,
            sort_dir=sort_dir,
        )

        assert [row["title"] for row in body["rows"]] == expected
