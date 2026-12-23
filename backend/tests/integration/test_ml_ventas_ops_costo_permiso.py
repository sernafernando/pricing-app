"""Ventas ML hides a sale's LIST cost without `productos.ver_costos` (#2496, #2519 follow-up).

Owner 09/12: "los vendedores deben ver el costo SI, ya te lo dije". The cost frozen on a
sale (`ml_order_item_costos`) is costo SI on the sale date when the product has one
(`fuente` `costo_si_*`), else the ERP list cost (any other `fuente`). Without
`productos.ver_costos`:

- a costo SI sale renders exactly as for a permitted user;
- a list-cost item hides its cost, and a sale (or pack, row, KPI set) holding one hides
  its goods cost, its markup and its Total Gauss -- beside the neto sin IVA, the Total
  Gauss gives the cost back -- flagged `costo_oculto` so the screen shows "***".
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.ml_group_metrics import MlGroupMetrics
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_venta_deduccion import MlVentaDeduccion
from app.routers import ml_ventas_ops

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

# A costo SI sale: both items costed at costo SI.
SI, PACK_SI = 93901, 93990
# A list-cost sale: MLA1 at the ERP list cost, MLA2 at costo SI.
LISTA, PACK_LISTA = 93902, 93991

ITEMS = (("MLA1", "gold_special", 2, Decimal("1000.00")), ("MLA2", "gold_pro", 1, Decimal("12.50")))
FUENTES = {SI: {"MLA1": "costo_si_pub", "MLA2": "costo_si_sku"}, LISTA: {"MLA1": "erp_sku", "MLA2": "costo_si_pub"}}


def _sale(db, order_id: int, pack_id: int) -> None:
    _venta(db, order_id, pack_id=pack_id, items=ITEMS, costo="2012.50")
    for mla, fuente in FUENTES[order_id].items():
        db.query(MlOrderItemCosto).filter(
            MlOrderItemCosto.order_id == order_id, MlOrderItemCosto.item_id == mla
        ).update({"fuente": fuente})
    db.add(MlVentaDeduccion(order_id=order_id, code="costo_mercaderia", orden=1, monto=Decimal("2012.50")))
    db.add(
        MlGroupMetrics(
            group_key=f"p:{pack_id}",
            neto=None,
            neto_sin_iva=None,
            costo_mercaderia=Decimal("2012.50"),
            total_gauss=Decimal("2132.23"),
            markup_pct=Decimal("106.61"),
            gauss_status="ok",
            member_order_ids=[order_id],
            formula_version=2,
            computed_at=datetime.now(timezone.utc),
        )
    )


@pytest.fixture()
def ventas(db, rol_admin, grant_permiso):
    """Each sale is the only member of its own pack, with its frozen costs and stored order and pack metrics."""
    grant_permiso(rol_admin, "ml_ops.ver")
    _sale(db, SI, PACK_SI)
    _sale(db, LISTA, PACK_LISTA)
    db.commit()


@pytest.fixture()
def ver_costos(rol_admin, grant_permiso):
    grant_permiso(rol_admin, "productos.ver_costos")


# ── GET /orders/{id} ──────────────────────────────────────────────────


def _detail(client, headers, order_id: int) -> dict:
    response = client.get(f"/api/ml-ventas-ops/orders/{order_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _detail_figures(body: dict) -> dict:
    cadena = body["cadena_total_gauss"]
    return {
        "items": [
            (i["costo_origen"], i["costo_unitario_ars"], i["costo_oculto"]) for i in cadena["costo_mercaderia_items"]
        ],
        "costo": next(linea["monto"] for linea in cadena["lineas"] if linea["code"] == "costo_mercaderia"),
        "markup": cadena["markup"],
        "total_gauss": (cadena["total_gauss"], body["total_gauss"]),
        "costo_oculto": cadena["costo_oculto"],
    }


VISIBLE_DETAIL = {
    "items": [(1000.0, 1000.0, False), (12.5, 12.5, False)],
    "costo": 2012.5,
    "markup": 106.61,
    "total_gauss": (2132.23, 2132.23),
    "costo_oculto": False,
}


@pytest.mark.usefixtures("ventas")
class TestDetail:
    def test_a_costo_si_sale_stays_fully_visible_without_ver_costos(self, client, admin_auth_headers):
        assert _detail_figures(_detail(client, admin_auth_headers, SI)) == VISIBLE_DETAIL

    def test_a_list_cost_sale_hides_its_list_cost_markup_and_total_gauss_without_ver_costos(
        self, client, admin_auth_headers
    ):
        assert _detail_figures(_detail(client, admin_auth_headers, LISTA)) == {
            # MLA2 is costo SI: it stays.
            "items": [(None, None, True), (12.5, 12.5, False)],
            "costo": None,
            "markup": None,
            "total_gauss": (None, None),
            "costo_oculto": True,
        }

    def test_hiding_keeps_the_non_cost_fields(self, client, admin_auth_headers):
        body = _detail(client, admin_auth_headers, LISTA)

        assert [
            (i["item_id"], i["quantity"], i["conocido"], i["fuente"])
            for i in body["cadena_total_gauss"]["costo_mercaderia_items"]
        ] == [("MLA1", 2, True, "erp_sku"), ("MLA2", 1, True, "costo_si_pub")]

    @pytest.mark.usefixtures("ver_costos")
    def test_with_ver_costos_a_list_cost_sale_is_fully_visible(self, client, admin_auth_headers):
        assert _detail_figures(_detail(client, admin_auth_headers, LISTA)) == VISIBLE_DETAIL


# ── GET /sales ────────────────────────────────────────────────────────


def _listing_figures(body: dict, order_id: int) -> tuple:
    order, group = _order(body, order_id), _group_holding(body, order_id)
    return (
        order["costo_mercaderia"],
        order["markup"],
        order["total_gauss"],
        order["costo_oculto"],
        group["costo_mercaderia"],
        group["total_gauss"],
        group["costo_oculto"],
    )


VISIBLE_ROW = (2012.5, 106.61, 2132.23, False, 2012.5, 2132.23, False)
HIDDEN_ROW = (None, None, None, True, None, None, True)


@pytest.mark.usefixtures("ventas")
class TestListing:
    def test_without_ver_costos_only_the_list_cost_sale_is_hidden(self, db, client, admin_auth_headers):
        body = _listing(db, client, admin_auth_headers)

        assert _listing_figures(body, SI) == VISIBLE_ROW
        assert _listing_figures(body, LISTA) == HIDDEN_ROW

    @pytest.mark.usefixtures("ver_costos")
    def test_with_ver_costos_both_are_visible(self, db, client, admin_auth_headers):
        body = _listing(db, client, admin_auth_headers)

        assert _listing_figures(body, SI) == VISIBLE_ROW
        assert _listing_figures(body, LISTA) == VISIBLE_ROW


# ── GET /sales/export ─────────────────────────────────────────────────

EXPORT_COLUMNS = ("costo_unitario", "costo_total", "markup_pct", "total_gauss")
VISIBLE_CELLS = ("1000,00 | 12,50", "2012,50", "106,61", "2132,23")


def _cells(rows: list[dict], order_id: int) -> tuple:
    row = next(r for r in rows if r["orden"] == str(order_id))
    return tuple(row[column] for column in EXPORT_COLUMNS)


@pytest.mark.usefixtures("ventas")
class TestExport:
    def test_without_ver_costos_only_the_list_cost_cells_are_empty(self, db, client, admin_auth_headers):
        rows = _export(db, client, admin_auth_headers)

        assert _cells(rows, SI) == VISIBLE_CELLS
        # MLA1's list cost is blank, MLA2's costo SI stays; the columns stay.
        assert _cells(rows, LISTA) == (" | 12,50", "", "", "")
        assert rows[0]["neto_sin_iva"] == "4132,23"

    @pytest.mark.usefixtures("ver_costos")
    def test_with_ver_costos_every_cell_is_filled(self, db, client, admin_auth_headers):
        rows = _export(db, client, admin_auth_headers)

        assert _cells(rows, SI) == VISIBLE_CELLS
        assert _cells(rows, LISTA) == VISIBLE_CELLS


# ── GET /packs/{id} ───────────────────────────────────────────────────


def _pack(client, headers, pack_id: int) -> tuple:
    response = client.get(f"/api/ml-ventas-ops/packs/{pack_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["costo_mercaderia"], body["markup"], body["total_gauss"], body["costo_oculto"]


VISIBLE_PACK = (2012.5, 106.61, 2132.23, False)


@pytest.mark.usefixtures("ventas")
class TestPack:
    def test_without_ver_costos_only_the_list_cost_pack_is_hidden(self, client, admin_auth_headers):
        assert _pack(client, admin_auth_headers, PACK_SI) == VISIBLE_PACK
        assert _pack(client, admin_auth_headers, PACK_LISTA) == (None, None, None, True)

    @pytest.mark.usefixtures("ver_costos")
    def test_with_ver_costos_both_are_visible(self, client, admin_auth_headers):
        assert _pack(client, admin_auth_headers, PACK_SI) == VISIBLE_PACK
        assert _pack(client, admin_auth_headers, PACK_LISTA) == VISIBLE_PACK


# ── GET /sales?sort= ──────────────────────────────────────────────────


def _sorted(client, headers, sort: str):
    return client.get("/api/ml-ventas-ops/sales", params={**ALL_ON, "sort": sort}, headers=headers)


@pytest.mark.usefixtures("ventas")
class TestSort:
    """A hidden row sorted by its real Total Gauss between visible costo SI rows would bracket its list cost."""

    @pytest.mark.parametrize("sort", ["total_gauss"])
    def test_without_ver_costos_a_cost_derived_sort_is_refused_like_tplink_solo(self, client, admin_auth_headers, sort):
        response = _sorted(client, admin_auth_headers, sort)

        assert response.status_code == 422
        # The app's error envelope, the same one `tplink.solo`'s refusal of this sort goes out in.
        assert response.json() == {"error": {"code": "VALIDATION_ERROR", "message": f"sort inválido: {sort!r}"}}

    def test_total_gauss_is_the_cost_derived_sort(self):
        assert ml_ventas_ops.COST_SORTS == ("total_gauss",)
        assert set(ml_ventas_ops.SALE_SORTS) - set(ml_ventas_ops.COST_SORTS) == {"date_created", "ml_last_updated"}

    @pytest.mark.parametrize("sort", ["date_created", "ml_last_updated"])
    def test_without_ver_costos_a_non_cost_sort_still_works(self, client, admin_auth_headers, sort):
        assert _sorted(client, admin_auth_headers, sort).status_code == 200

    @pytest.mark.usefixtures("ver_costos")
    def test_with_ver_costos_sorting_by_total_gauss_works(self, client, admin_auth_headers):
        response = _sorted(client, admin_auth_headers, "total_gauss")

        assert response.status_code == 200, response.text
        assert {o["order_id"] for g in response.json()["sales"] for o in g["orders"]} >= {SI, LISTA}


# ── GET /sales/kpis ───────────────────────────────────────────────────


def _kpis(client, headers, **params) -> tuple:
    response = client.get("/api/ml-ventas-ops/sales/kpis", params={**ALL_ON, **params}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["total_gauss_sum"], body["markup_weighted_pct"], body["costo_oculto"]


@pytest.mark.usefixtures("ventas")
class TestKpis:
    def test_without_ver_costos_a_costo_si_only_set_stays_visible(self, client, admin_auth_headers):
        total, markup, oculto = _kpis(client, admin_auth_headers, q=str(SI))

        assert (total, markup is not None, oculto) == (pytest.approx(2132.23), True, False)

    def test_without_ver_costos_a_set_with_a_list_cost_sale_hides_total_gauss_and_markup(
        self, client, admin_auth_headers
    ):
        assert _kpis(client, admin_auth_headers) == (None, None, True)
        assert _kpis(client, admin_auth_headers, q=str(LISTA)) == (None, None, True)

    @pytest.mark.usefixtures("ver_costos")
    def test_with_ver_costos_the_whole_set_is_visible(self, client, admin_auth_headers):
        total, markup, oculto = _kpis(client, admin_auth_headers)

        assert (total, markup is not None, oculto) == (pytest.approx(2 * 2132.23), True, False)
