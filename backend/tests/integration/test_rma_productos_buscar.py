"""The RMA product search keeps the raw ERP cost for RMA users (owner 09/12: 'RMA tiene que ver los costos').

`GET /productos` blanks the ERP list cost without `productos.ver_costos`; the RMA case modal prefills an item's price
with `precio_lista_ml || costo`, so it searches through `GET /rma-seguimiento/productos/buscar`, gated only by
`rma.ver`, which returns the raw cost. Same search operators as the Productos listing. Invented data.
"""

from __future__ import annotations

import pytest

from app.models.producto import ProductoERP, ProductoPricing
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.integration.test_productos_listing_item_ids import _guard_incompatible_raw_sql

import app.models.item_cost_list_history  # noqa: F401
import app.models.commercial_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
import app.models.precio_gremio_override  # noqa: F401

pytestmark = pytest.mark.usefixtures("costo_si_lista")

CON_PRECIO, SIN_PRECIO, OTRO = 9831, 9832, 9833
URL = "/api/rma-seguimiento/productos/buscar"


@pytest.fixture()
def catalogo(db):
    _guard_incompatible_raw_sql(db)
    for item_id, codigo, descripcion in (
        (CON_PRECIO, "RMAB-1", "Mouse inalambrico"),
        (SIN_PRECIO, "RMAB-2", "Mouse cableado"),
        (OTRO, "RMAB-3", "Teclado"),
    ):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=codigo,
                descripcion=descripcion,
                marca="MARCA",
                costo=12_345.0,
                moneda_costo="USD",
                stock=4,
                iva=21.0,
                envio=0.0,
                activo=True,
            )
        )
    db.flush()
    db.add(ProductoPricing(item_id=CON_PRECIO, precio_lista_ml=90_000.0))
    db.flush()


@pytest.fixture()
def usuario_rma(rol_ventas, grant_permiso):
    """An RMA user as in prod (SOPORTE / VENTAS): `rma.ver`, no `productos.ver_costos`."""
    grant_permiso(rol_ventas, "rma.ver")


def test_an_rma_user_gets_the_raw_cost_from_the_rma_search(client, auth_headers, catalogo, usuario_rma):
    response = client.get(URL, params={"search": "mouse"}, headers=auth_headers)

    assert response.status_code == 200, response.text
    filas = {p["item_id"]: p for p in response.json()}
    assert set(filas) == {CON_PRECIO, SIN_PRECIO}
    assert filas[CON_PRECIO] == {
        "item_id": CON_PRECIO,
        "codigo": "RMAB-1",
        "descripcion": "Mouse inalambrico",
        "marca": "MARCA",
        "stock": 4,
        "precio_lista_ml": 90_000.0,
        "costo": 12_345.0,
        "moneda_costo": "USD",
    }
    assert filas[SIN_PRECIO]["precio_lista_ml"] is None
    assert filas[SIN_PRECIO]["costo"] == 12_345.0


def test_the_same_rma_user_gets_no_cost_from_the_productos_listing(client, auth_headers, catalogo, usuario_rma):
    response = client.get("/api/productos", params={"search": "RMAB", "page_size": 10, "page": 1}, headers=auth_headers)

    assert response.status_code == 200, response.text
    assert {p["item_id"]: p["costo"] for p in response.json()["productos"]} == {
        CON_PRECIO: None,
        SIN_PRECIO: None,
        OTRO: None,
    }


def test_the_rma_search_uses_the_listing_operators(client, auth_headers, catalogo, usuario_rma):
    response = client.get(URL, params={"search": "codigo:rmab-3"}, headers=auth_headers)

    assert response.status_code == 200, response.text
    assert [p["item_id"] for p in response.json()] == [OTRO]


def test_the_rma_search_returns_at_most_limite_rows(client, auth_headers, catalogo, usuario_rma):
    response = client.get(URL, params={"search": "RMAB", "limite": 2}, headers=auth_headers)

    assert response.status_code == 200, response.text
    assert len(response.json()) == 2


def test_without_rma_ver_the_rma_search_is_forbidden(client, auth_headers, catalogo, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "productos.ver")

    response = client.get(URL, params={"search": "mouse"}, headers=auth_headers)

    assert response.status_code == 403, response.text
