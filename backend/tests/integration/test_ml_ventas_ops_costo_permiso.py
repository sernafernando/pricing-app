"""Sale cost figures of Ventas ML only with `productos.ver_costos` (#2496, #2519 follow-up).

The cost frozen on a sale (`ml_order_item_costos`: costo SI on the sale date when the
product has one, else the ERP list cost) and every figure derived from it -- the
order's goods cost and its markup -- are blanked server-side for a `ml_ops.ver`
user without `productos.ver_costos`: in the order detail, the listing, the pack
detail, the KPI weighted markup and the CSV export.
The export keeps its columns (stable layout), only the cells are empty.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.ml_group_metrics import MlGroupMetrics
from app.models.ml_venta_deduccion import MlVentaDeduccion

from .test_ml_ventas_ops_b9_columns import (  # noqa: F401 -- fixtures
    ALL_ON,
    _bg_sessions,
    _export,
    _flag_on,
    _listing,
    _order,
    _venta,
)
from .test_ml_ventas_ops_sales_router import _group_holding

ORDER = 93901
PACK = 93990


@pytest.fixture()
def venta(db, rol_admin, grant_permiso):
    """One sale, the only member of pack `PACK`, with its frozen costs and its stored order and pack metrics."""
    grant_permiso(rol_admin, "ml_ops.ver")
    _venta(
        db,
        ORDER,
        pack_id=PACK,
        items=(("MLA1", "gold_special", 2, Decimal("1000.00")), ("MLA2", "gold_pro", 1, Decimal("12.50"))),
        costo="2012.50",
    )
    db.add(MlVentaDeduccion(order_id=ORDER, code="costo_mercaderia", orden=1, monto=Decimal("2012.50")))
    db.add(
        MlGroupMetrics(
            group_key=f"p:{PACK}",
            neto=None,
            neto_sin_iva=None,
            costo_mercaderia=Decimal("2012.50"),
            total_gauss=Decimal("2132.23"),
            markup_pct=Decimal("106.61"),
            gauss_status="ok",
            member_order_ids=[ORDER],
            formula_version=2,
            computed_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


def _detail(client, headers) -> dict:
    response = client.get(f"/api/ml-ventas-ops/orders/{ORDER}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _costo_linea(cadena: dict) -> dict:
    return next(linea for linea in cadena["lineas"] if linea["code"] == "costo_mercaderia")


@pytest.mark.usefixtures("venta")
class TestDetail:
    def test_without_ver_costos_every_cost_figure_is_null(self, client, admin_auth_headers):
        cadena = _detail(client, admin_auth_headers)["cadena_total_gauss"]

        assert [(i["costo_origen"], i["costo_unitario_ars"]) for i in cadena["costo_mercaderia_items"]] == [
            (None, None),
            (None, None),
        ]
        assert _costo_linea(cadena)["monto"] is None
        assert cadena["markup"] is None

    def test_without_ver_costos_the_non_cost_fields_stay(self, client, admin_auth_headers):
        body = _detail(client, admin_auth_headers)
        cadena = body["cadena_total_gauss"]

        assert [(i["item_id"], i["quantity"], i["conocido"]) for i in cadena["costo_mercaderia_items"]] == [
            ("MLA1", 2, True),
            ("MLA2", 1, True),
        ]
        assert cadena["total_gauss"] == pytest.approx(2132.23)
        assert body["total_gauss"] == pytest.approx(2132.23)

    def test_with_ver_costos_the_cost_figures_are_present(self, client, admin_auth_headers, rol_admin, grant_permiso):
        grant_permiso(rol_admin, "productos.ver_costos")

        cadena = _detail(client, admin_auth_headers)["cadena_total_gauss"]

        assert [i["costo_unitario_ars"] for i in cadena["costo_mercaderia_items"]] == [
            pytest.approx(1000.00),
            pytest.approx(12.50),
        ]
        assert [i["costo_origen"] for i in cadena["costo_mercaderia_items"]] == [
            pytest.approx(1000.00),
            pytest.approx(12.50),
        ]
        assert _costo_linea(cadena)["monto"] == pytest.approx(2012.50)
        assert cadena["markup"] == pytest.approx(106.61)


def _row(db, client, headers) -> dict:
    return next(r for r in _export(db, client, headers) if r["orden"] == str(ORDER))


@pytest.mark.usefixtures("venta")
class TestExport:
    def test_without_ver_costos_the_cost_cells_are_empty(self, db, client, admin_auth_headers):
        row = _row(db, client, admin_auth_headers)

        assert (row["costo_unitario"], row["costo_total"], row["markup_pct"]) == ("", "", "")

    def test_without_ver_costos_the_columns_and_the_rest_stay(self, db, client, admin_auth_headers):
        row = _row(db, client, admin_auth_headers)

        assert {"costo_unitario", "costo_total", "markup_pct"} <= row.keys()
        assert row["total_gauss"] == "2132,23"
        assert row["neto_sin_iva"] == "4132,23"
        assert row["tipo_publicacion"] == "Clásica | Premium"

    def test_with_ver_costos_the_cost_cells_are_filled(self, db, client, admin_auth_headers, rol_admin, grant_permiso):
        grant_permiso(rol_admin, "productos.ver_costos")

        row = _row(db, client, admin_auth_headers)

        assert (row["costo_unitario"], row["costo_total"], row["markup_pct"]) == (
            "1000,00 | 12,50",
            "2012,50",
            "106,61",
        )


def _listing_figures(db, client, headers) -> tuple:
    body = _listing(db, client, headers)
    order = _order(body, ORDER)
    return order["costo_mercaderia"], order["markup"], _group_holding(body, ORDER)["costo_mercaderia"]


@pytest.mark.usefixtures("venta")
class TestListing:
    def test_without_ver_costos_the_order_and_row_costs_and_the_markup_are_null(self, db, client, admin_auth_headers):
        assert _listing_figures(db, client, admin_auth_headers) == (None, None, None)

    def test_without_ver_costos_the_total_gauss_stays(self, db, client, admin_auth_headers):
        assert _order(_listing(db, client, admin_auth_headers), ORDER)["total_gauss"] == pytest.approx(2132.23)

    def test_with_ver_costos_they_are_present(self, db, client, admin_auth_headers, rol_admin, grant_permiso):
        grant_permiso(rol_admin, "productos.ver_costos")

        assert _listing_figures(db, client, admin_auth_headers) == (
            pytest.approx(2012.50),
            pytest.approx(106.61),
            pytest.approx(2012.50),
        )


def _pack(client, headers) -> dict:
    response = client.get(f"/api/ml-ventas-ops/packs/{PACK}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.usefixtures("venta")
class TestPack:
    def test_without_ver_costos_the_cost_and_the_markup_are_null(self, client, admin_auth_headers):
        body = _pack(client, admin_auth_headers)

        assert (body["costo_mercaderia"], body["markup"]) == (None, None)
        assert body["total_gauss"] == pytest.approx(2132.23)

    def test_with_ver_costos_they_are_present(self, client, admin_auth_headers, rol_admin, grant_permiso):
        grant_permiso(rol_admin, "productos.ver_costos")

        body = _pack(client, admin_auth_headers)

        assert (body["costo_mercaderia"], body["markup"]) == (pytest.approx(2012.50), pytest.approx(106.61))


def _kpis(client, headers) -> dict:
    response = client.get("/api/ml-ventas-ops/sales/kpis", params=ALL_ON, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.usefixtures("venta")
class TestKpis:
    def test_without_ver_costos_the_weighted_markup_is_null(self, client, admin_auth_headers):
        assert _kpis(client, admin_auth_headers)["markup_weighted_pct"] is None

    def test_with_ver_costos_the_weighted_markup_is_present(self, client, admin_auth_headers, rol_admin, grant_permiso):
        grant_permiso(rol_admin, "productos.ver_costos")

        assert _kpis(client, admin_auth_headers)["markup_weighted_pct"] is not None
