"""D3d: a Producto row of Publicaciones ML carries the units of its product still pending on open purchase orders
(`oc_pendiente`, Daniela: "así saber si es algo que va a ingresar"), as Productos and Tienda rows do; absent when nothing
is pending, and absent (the list still answers) when the purchase orders cannot be read."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.models.purchase_order_detail import PurchaseOrderDetail
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_pxq import PRODUCTS_URL, linked, reader  # noqa: F401
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.test_oc_pendiente_postgres import PRICING_OC

pytestmark = pytest.mark.postgres


def pendientes(client, headers) -> dict[str, float | None]:
    response = client.get(PRODUCTS_URL, headers=headers)
    assert response.status_code == 200, response.text
    return {row["key"]: row.get("oc_pendiente") for row in response.json()["rows"]}


@pytest.fixture()
def ordenes(pg):
    PurchaseOrderDetail.__table__.create(pg, checkfirst=True)
    with pg.begin() as conn:
        for statement in PRICING_OC:
            conn.execute(text(statement))
    yield
    with pg.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS pedidos_compra, pedido_compra_ocs, pedido_compra_ingresos, pedido_compra_arribo_progreso"
            )
        )
    PurchaseOrderDetail.__table__.drop(pg, checkfirst=True)


def test_a_product_row_carries_its_units_pending_on_open_purchase_orders(client, pg, reader, ordenes):
    linked(pg)
    with pg.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tb_purchase_order_detail (comp_id, bra_id, poh_id, pod_id, item_id, pod_qty, "
                "pod_confirmedqty, pod_isprocessed) VALUES "
                "(1, 1, 1, 1, 77, 10, NULL, false), (1, 1, 2, 2, 77, 5, 2, false), (1, 1, 3, 3, 78, 8, NULL, true)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO pedido_compra_ocs (pedido_id, oc_comp_id, oc_bra_id, oc_poh_id) "
                "VALUES (1, 1, 1, 1), (1, 1, 1, 2), (1, 1, 1, 3)"
            )
        )

    assert pendientes(client, reader) == {"77": 13.0, "78": None, "0": None}


def test_without_the_purchase_orders_the_list_still_answers(client, pg, reader):
    linked(pg)  # this world has no tb_purchase_order_detail

    assert pendientes(client, reader) == {"77": None, "78": None, "0": None}
