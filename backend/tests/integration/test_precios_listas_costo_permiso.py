"""`GET /productos/precios-listas` shows the ERP list cost only with `productos.ver_costos` (found by gbs in #2534).

Same rule as Tienda (#2519, owner 09/12: "los vendedores deben ver el costo SI"): the raw ERP cost is not costo SI,
so it is blanked server-side for a caller without the permission. The list's prices stay. Invented data.
"""

from __future__ import annotations

import pytest

from app.models.producto import ProductoERP, ProductoPricing

ITEM = 9821
VER_COSTOS = "productos.ver_costos"


@pytest.fixture(autouse=True)
def _ve_precios_por_lista(rol_ventas, grant_permiso) -> None:
    """The screen's own permission; the cost is what these tests check."""
    grant_permiso(rol_ventas, "productos.ver")


@pytest.fixture()
def producto(db):
    db.add(
        ProductoERP(
            item_id=ITEM,
            codigo="PLCP-1",
            descripcion="Producto precios listas",
            marca="MARCA",
            costo=123.45,
            moneda_costo="USD",
            iva=21.0,
            envio=0.0,
            activo=True,
        )
    )
    db.flush()
    db.add(ProductoPricing(item_id=ITEM, precio_lista_ml=90_000.0))
    db.flush()


def _fila(client, headers) -> dict:
    response = client.get("/api/productos/precios-listas?search=PLCP-1", headers=headers)
    assert response.status_code == 200, response.text
    (fila,) = [p for p in response.json()["productos"] if p["item_id"] == ITEM]
    return fila


def test_without_productos_ver_costos_the_list_cost_is_blank(client, auth_headers, producto):
    fila = _fila(client, auth_headers)

    assert fila["costo"] is None
    assert fila["moneda_costo"] == "USD"
    assert fila["codigo"] == "PLCP-1"


def test_with_productos_ver_costos_the_list_cost_is_there(client, auth_headers, producto, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, VER_COSTOS)

    assert _fila(client, auth_headers)["costo"] == 123.45


def test_with_productos_ver_costos_an_unknown_erp_cost_stays_null(
    client, auth_headers, producto, db, rol_ventas, grant_permiso
):
    """The ERP has no cost for it: null, never 0 and never an error (#2534's case, with the permission)."""
    grant_permiso(rol_ventas, VER_COSTOS)
    db.query(ProductoERP).filter(ProductoERP.item_id == ITEM).update({ProductoERP.costo: None})
    db.flush()

    fila = _fila(client, auth_headers)

    assert fila["costo"] is None
    assert fila["moneda_costo"] == "USD"
