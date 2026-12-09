"""Productos shows costo SI to everyone; the raw ERP list cost and the PPP only with `productos.ver_costos`.

Same rule as Tienda (#2519), now for the Productos screen's reads: `GET /productos`, `GET /productos/{item_id}`,
`GET /productos/{item_id}/detalle` and the current-view export. Without `productos.ver_costos` the server blanks the
ERP list cost (`costo`, and `costo_ars`, which is that list cost in pesos) and the ERP weighted-average cost (`ppp`);
costo SI (`costo_si`), `moneda_costo` and the markups (all over costo SI) stay (owner 09/12: "los vendedores deben ver
el costo SI, ya te lo dije"). Sorting `GET /productos` by the list cost is ignored without it (the order would reveal
it). Invented data.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.api.endpoints import productos_listing
from app.models.producto import ProductoERP, ProductoPricing
from app.services.costo_ppp_service import PppSource
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.integration.test_productos_listing_item_ids import _guard_incompatible_raw_sql

import app.models.item_cost_list_history  # noqa: F401
import app.models.commercial_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
import app.models.precio_gremio_override  # noqa: F401

pytestmark = pytest.mark.usefixtures("costo_si_lista")

CARO, BARATO = 9821, 9822
VER_COSTOS = "productos.ver_costos"


@pytest.fixture()
def catalogo(db, monkeypatch):
    """Two ARS products (list cost 50,000 and 20,000, no costo SI step: costo SI = 'lista'), both with a PPP."""
    _guard_incompatible_raw_sql(db)
    for item_id, costo in ((CARO, 50_000.0), (BARATO, 20_000.0)):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"PCLP-{item_id}",
                descripcion="Producto",
                marca="MARCA",
                costo=costo,
                moneda_costo="ARS",
                iva=21.0,
                envio=0.0,
                activo=True,
            )
        )
    db.flush()
    for item_id in (CARO, BARATO):
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=90_000.0, markup_calculado=30.0))
    db.flush()
    monkeypatch.setattr(
        productos_listing,
        "resolver_ppp_batch",
        lambda db, ids: {i: PppSource(costo_ppp=45_000.0, costo_ppp_fecha=date(2026, 12, 1)) for i in ids},
    )


@pytest.fixture()
def vendedor(rol_ventas, grant_permiso):
    """A role that sees products (and their pricing info) without `productos.ver_costos`."""
    grant_permiso(rol_ventas, "productos.ver")
    grant_permiso(rol_ventas, "productos.ver_info_pricing")


def _filas(client, headers, query: str = "") -> dict:
    response = client.get(f"/api/productos?page=1&page_size=20&search=PCLP{query}", headers=headers)
    assert response.status_code == 200, response.text
    return {p["item_id"]: p for p in response.json()["productos"]}


# S1: GET /productos


def test_the_listing_blanks_the_list_cost_and_ppp_but_keeps_costo_si(client, auth_headers, catalogo, vendedor):
    fila = _filas(client, auth_headers)[CARO]

    assert (fila["costo"], fila["costo_ars"], fila["ppp"]) == (None, None, None)
    assert fila["costo_si"]["costo"] == 50_000.0
    assert fila["costo_si"]["fuente"] == "lista"
    assert fila["moneda_costo"] == "ARS"
    assert fila["markup"] == 30.0


def test_the_listing_has_every_cost_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    fila = _filas(client, auth_headers)[CARO]

    assert (fila["costo"], fila["costo_ars"]) == (50_000.0, 50_000.0)
    assert fila["ppp"] is not None
    assert fila["costo_si"]["costo"] == 50_000.0


def _orden(client, headers, direccion: str) -> list[int]:
    filas = _filas(client, headers, f"&orden_campos=costo&orden_direcciones={direccion}")
    return [i for i in filas if i in (CARO, BARATO)]


def test_sorting_the_listing_by_the_list_cost_is_ignored_without_productos_ver_costos(
    client, auth_headers, catalogo, vendedor
):
    assert _orden(client, auth_headers, "asc") == _orden(client, auth_headers, "desc")


def test_sorting_the_listing_by_the_list_cost_works_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    assert _orden(client, auth_headers, "asc") == [BARATO, CARO]
    assert _orden(client, auth_headers, "desc") == [CARO, BARATO]


# S2: GET /productos/{item_id}


def _producto(client, headers) -> dict:
    response = client.get(f"/api/productos/{CARO}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_product_blanks_the_list_cost_and_ppp_but_keeps_costo_si(client, auth_headers, catalogo, vendedor):
    producto = _producto(client, auth_headers)

    assert (producto["costo"], producto["costo_ars"], producto["ppp"]) == (None, None, None)
    assert producto["costo_si"]["costo"] == 50_000.0
    assert producto["moneda_costo"] == "ARS"


def test_the_product_has_every_cost_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    producto = _producto(client, auth_headers)

    assert (producto["costo"], producto["costo_ars"]) == (50_000.0, 50_000.0)
    assert producto["ppp"] is not None
    assert producto["costo_si"]["costo"] == 50_000.0


# S3: GET /productos/{item_id}/detalle


def _detalle(client, headers) -> dict:
    response = client.get(f"/api/productos/{CARO}/detalle", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["producto"]


def test_the_detail_blanks_the_list_cost_but_keeps_costo_si(client, auth_headers, catalogo, vendedor):
    detalle = _detalle(client, auth_headers)

    assert (detalle["costo"], detalle["costo_ars"]) == (None, None)
    assert detalle["costo_si"]["costo"] == 50_000.0
    assert detalle["moneda_costo"] == "ARS"


def test_the_detail_has_the_list_cost_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    detalle = _detalle(client, auth_headers)

    assert (detalle["costo"], detalle["costo_ars"]) == (50_000.0, 50_000.0)
    assert detalle["costo_si"]["costo"] == 50_000.0


# GET /productos/precios-listas (the "Precios por Lista" screen, found reviewing this PR)


def _precios_listas(client, headers) -> dict:
    response = client.get("/api/productos/precios-listas?search=PCLP", headers=headers)
    assert response.status_code == 200, response.text
    return {p["item_id"]: p for p in response.json()["productos"]}[CARO]


def test_the_price_lists_blank_the_list_cost(client, auth_headers, catalogo, vendedor):
    fila = _precios_listas(client, auth_headers)

    assert fila["costo"] is None
    assert fila["moneda_costo"] == "ARS"


def test_the_price_lists_have_the_list_cost_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    assert _precios_listas(client, auth_headers)["costo"] == 50_000.0
