"""The listings and the product detail carry `envio_clasica_rango` for the "Verificar costo de envío" badge.

Owner (21/12): "si el problema es de envío que clásica tenga un badge de que hay que verificar costo de envío".
Productos (`/productos`, also Publicaciones ML's price columns), Tienda (`/productos/tienda`, column and row panel) and
the product detail (`/productos/{item_id}`) send the range of the Clásica MLAs' shipping costs when they differ.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

import app.models.commercial_transaction  # noqa: F401
import app.models.item_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
from app.models.producto import ProductoERP, ProductoPricing
from app.models.publicacion_ml import PublicacionML
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)
from tests.integration.test_productos_ppp import _guard_incompatible_raw_sql

pytestmark = [pytest.mark.usefixtures("costo_si_lista")]

FETCH = "app.services.envio_real_service._fetch_list_cost_by_mla"
RANGO_ITEM, IGUAL_ITEM, UNA_ITEM = 9301, 9302, 9303
COSTOS = {
    # TL-WA850RE: four Clásica MLAs at different costs
    "MLA9301A": 6790.0,
    "MLA9301B": 7290.0,
    "MLA9301C": 7790.0,
    "MLA9301D": 8290.0,
    # equal costs
    "MLA9302A": 7290.0,
    "MLA9302B": 7290.0,
    # a single MLA
    "MLA9303A": 6790.0,
}


@pytest.fixture(autouse=True)
def _ventas_ve_productos(grant_permiso, rol_ventas):
    grant_permiso(rol_ventas, "productos.ver")
    grant_permiso(rol_ventas, "productos.ver_tienda")
    grant_permiso(rol_ventas, "productos.ver_costos")


@pytest.fixture()
def productos(db) -> None:
    for item_id in (RANGO_ITEM, IGUAL_ITEM, UNA_ITEM):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"ENVIO-{item_id}",
                descripcion=f"Producto envio {item_id}",
                costo=20000,
                moneda_costo="ARS",
                iva=21.0,
                stock=10,
                activo=True,
                envio=400.0,
            )
        )
    db.flush()
    for item_id in (RANGO_ITEM, IGUAL_ITEM, UNA_ITEM):
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=41000.0))
    for mla in COSTOS:
        db.add(PublicacionML(mla=mla, item_id=int(mla[3:7]), pricelist_id=4, activo=True))
    db.flush()


RANGO_TLWA = {"minimo": 6790.0, "maximo": 8290.0, "usado": 8290.0}
ESPERADO = {RANGO_ITEM: RANGO_TLWA, IGUAL_ITEM: None, UNA_ITEM: None}


@pytest.mark.parametrize("item_id", [RANGO_ITEM, IGUAL_ITEM, UNA_ITEM])
def test_the_detail_carries_the_range_only_when_the_clasica_costs_differ(client, auth_headers, productos, item_id):
    with patch(FETCH, return_value=dict(COSTOS)):
        response = client.get(f"/api/productos/{item_id}", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert response.json()["envio_clasica_rango"] == ESPERADO[item_id]


@pytest.mark.parametrize("endpoint", ["/api/productos", "/api/productos/tienda"])
def test_the_listings_carry_the_range_only_when_the_clasica_costs_differ(client, auth_headers, db, productos, endpoint):
    _guard_incompatible_raw_sql(db)

    with patch(FETCH, return_value=dict(COSTOS)):
        response = client.get(f"{endpoint}?page=1&page_size=50", headers=auth_headers)

    assert response.status_code == 200, response.text
    rangos = {p["item_id"]: p["envio_clasica_rango"] for p in response.json()["productos"]}
    assert {item_id: rangos[item_id] for item_id in ESPERADO} == ESPERADO
