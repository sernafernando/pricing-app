"""
`GET /api/productos/tienda` with a product whose ERP cost is unknown (`costo` NULL): the listing answers, and that
product's cost stays unknown (NULL in pesos too), never 0 and never negative (owner rule).

A USD product with a NULL cost used to fail the whole listing with a 500 (`None * float` in `convertir_a_pesos`).
"""

# ruff: noqa: F811 -- the fixtures are imported from the Tienda order tests and used by name

from __future__ import annotations

import pytest

from app.models.producto import ProductoERP, ProductoPricing
from tests.integration.test_productos_tienda_orden import (  # noqa: F401  (fixtures)
    _guard_incompatible_raw_sql,
    costo_si_lista,
    pytestmark,
    tipo_cambio_usd,
)

ENDPOINT = "/api/productos/tienda?page=1&page_size=50"


@pytest.fixture(autouse=True)
def ve_costos(rol_ventas, grant_permiso):
    """These tests read the list cost, which Tienda shows only with `productos.ver_costos`."""
    grant_permiso(rol_ventas, "productos.ver_costos")
    grant_permiso(rol_ventas, "productos.ver_tienda")


def _producto(db, item_id: int, moneda: str, costo):
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"C{item_id}",
            descripcion=f"Producto {item_id}",
            marca="ASUS",
            categoria="NOTEBOOKS",
            costo=costo,
            moneda_costo=moneda,
            iva=21.0,
            envio=0.0,
            stock=1,
            activo=True,
        )
    )
    db.flush()
    db.add(ProductoPricing(item_id=item_id, precio_lista_ml=100000.0))
    db.flush()


def _fila(response, item_id: int) -> dict:
    assert response.status_code == 200, response.text
    return next(p for p in response.json()["productos"] if p["item_id"] == item_id)


@pytest.mark.parametrize("moneda", ["USD", "ARS"])
def test_a_null_cost_stays_unknown_and_the_listing_answers(client, auth_headers, db, tipo_cambio_usd, moneda):
    _guard_incompatible_raw_sql(db)
    _producto(db, 9101, moneda, None)
    _producto(db, 9102, "USD", 10.0)

    response = client.get(ENDPOINT, headers=auth_headers)

    sin_costo = _fila(response, 9101)
    assert sin_costo["costo"] is None
    assert sin_costo["costo_ars"] is None
    # The other products keep their cost in pesos.
    assert _fila(response, 9102)["costo_ars"] > 0


def test_a_null_usd_cost_without_a_rate_also_answers(client, auth_headers, db):
    _guard_incompatible_raw_sql(db)
    _producto(db, 9103, "USD", None)

    response = client.get(ENDPOINT, headers=auth_headers)

    fila = _fila(response, 9103)
    assert fila["costo"] is None
    assert fila["costo_ars"] is None
