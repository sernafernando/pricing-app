"""Sale cost figures of Ventas ML only with `productos.ver_costos` (#2496, #2519 follow-up).

The cost frozen on a sale (`ml_order_item_costos`: costo SI on the sale date when the
product has one, else the ERP list cost) and every figure derived from it -- the
order's goods cost and its markup -- are blanked server-side for a `ml_ops.ver`
user without `productos.ver_costos`, in the order detail and in the CSV export.
The export keeps its columns (stable layout), only the cells are empty.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.ml_venta_deduccion import MlVentaDeduccion

from .test_ml_ventas_ops_b9_columns import _bg_sessions, _export, _flag_on, _venta  # noqa: F401 -- fixtures

ORDER = 93901


@pytest.fixture()
def venta(db, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "ml_ops.ver")
    _venta(
        db,
        ORDER,
        items=(("MLA1", "gold_special", 2, Decimal("1000.00")), ("MLA2", "gold_pro", 1, Decimal("12.50"))),
        costo="2012.50",
    )
    db.add(MlVentaDeduccion(order_id=ORDER, code="costo_mercaderia", orden=1, monto=Decimal("2012.50")))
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
