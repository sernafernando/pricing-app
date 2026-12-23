"""
A product whose ERP cost is unknown (`costo` NULL) in the product detail (`GET /api/productos/{id}/detalle`, the
info modal) and in the price lists (`GET /api/productos/precios-listas`, the pricing modal): both answer, and the
cost stays unknown, NULL in pesos too, never 0 and never negative (owner rule). Both used to fail with a 500 on
`float(None)`.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.models.producto import ProductoERP, ProductoPricing
from tests.conftest import make_access_token
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)

pytestmark = pytest.mark.usefixtures("costo_si_lista")

ITEM = 9601


def _sin_costo(db, moneda: str) -> None:
    db.add(
        ProductoERP(
            item_id=ITEM,
            codigo="SIN-COSTO-DET",
            descripcion="Producto sin costo",
            marca="Marca",
            categoria="Categoria",
            subcategoria_id=7,
            stock=2,
            costo=None,
            moneda_costo=moneda,
            iva=21.0,
            activo=True,
        )
    )
    db.add(ProductoPricing(item_id=ITEM, precio_lista_ml=2500))
    db.commit()


@pytest.mark.parametrize("moneda", ["USD", "ARS"])
def test_the_detail_answers_with_the_cost_unknown(client, db, active_user, rol_ventas, grant_permiso, moneda):
    grant_permiso(rol_ventas, "productos.ver_info_basica")
    grant_permiso(rol_ventas, "productos.ver_info_pricing")
    _sin_costo(db, moneda)

    with (
        patch("app.api.endpoints.productos_detail.resolver_costo_envio", return_value=150.0),
        patch("app.services.pricing_calculator.obtener_tipo_cambio_actual", return_value=1000.0),
        patch("app.services.pricing_calculator.obtener_grupo_subcategoria", return_value=3),
        patch("app.services.pricing_calculator.obtener_comision_base", return_value=15.5),
    ):
        response = client.get(
            f"/api/productos/{ITEM}/detalle", headers={"Authorization": f"Bearer {make_access_token(active_user)}"}
        )

    assert response.status_code == 200, response.text
    producto = response.json()["producto"]
    assert producto["moneda_costo"] == moneda
    assert producto["costo"] is None
    assert producto["costo_ars"] is None


@pytest.mark.parametrize("moneda", ["USD", "ARS"])
def test_the_price_lists_answer_with_the_cost_unknown(client, db, auth_headers, rol_ventas, grant_permiso, moneda):
    grant_permiso(rol_ventas, "productos.ver")
    _sin_costo(db, moneda)

    response = client.get("/api/productos/precios-listas?search=SIN-COSTO-DET", headers=auth_headers)

    assert response.status_code == 200, response.text
    fila = next(p for p in response.json()["productos"] if p["item_id"] == ITEM)
    assert fila["costo"] is None
    assert fila["moneda_costo"] == moneda
