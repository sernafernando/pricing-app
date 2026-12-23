"""
Productos (`GET /api/productos` and `GET /api/productos/{item_id}`) with a product whose ERP cost is unknown
(`costo` NULL): both answer, and the cost stays unknown (NULL in pesos too), never 0 and never negative (owner rule).
"""

# ruff: noqa: F811 -- the fixtures are imported from the Productos item_ids tests and used by name

from __future__ import annotations

import pytest

from app.models.producto import ProductoERP, ProductoPricing
from tests.integration.test_productos_listing_item_ids import (  # noqa: F401  (fixtures and the SQLite guard)
    _guard_incompatible_raw_sql,
    _ventas_ve_productos,
    costo_si_lista,
    pytestmark,
)


@pytest.fixture()
def sin_costo(db) -> None:
    for item_id, moneda in ((9501, "USD"), (9502, "ARS")):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"SIN-COSTO-{item_id}",
                descripcion=f"Producto {item_id}",
                costo=None,
                moneda_costo=moneda,
                iva=21.0,
                activo=True,
                envio=0.0,
            )
        )
        db.flush()
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=1000.0))
    db.flush()


def test_the_listing_answers_and_keeps_the_cost_unknown(client, auth_headers, db, sin_costo):
    _guard_incompatible_raw_sql(db)

    response = client.get("/api/productos?page=1&page_size=50&item_ids=9501,9502", headers=auth_headers)

    assert response.status_code == 200, response.text
    filas = {p["item_id"]: p for p in response.json()["productos"]}
    assert sorted(filas) == [9501, 9502]
    for fila in filas.values():
        assert fila["costo"] is None
        assert fila["costo_ars"] is None


@pytest.mark.parametrize("item_id", [9501, 9502])
def test_the_detail_answers_and_keeps_the_cost_unknown(client, auth_headers, db, sin_costo, item_id):
    _guard_incompatible_raw_sql(db)

    response = client.get(f"/api/productos/{item_id}", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert response.json()["costo"] is None
    assert response.json()["costo_ars"] is None
