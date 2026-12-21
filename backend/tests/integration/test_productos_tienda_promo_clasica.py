"""
`GET /api/productos/tienda` carries, per product, the promotions active on its Clásica publication
(`promos_clasica_activas`, the Publicaciones ML panel's "Activa ahora" rows), which Precio Clásica shows in place of
the best offer across listings (owner 21/12). Without one the field is empty, never another listing's promotion.
"""

# ruff: noqa: F811 -- the fixtures are imported from the Tienda order tests and used by name

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from app.models.producto import ProductoERP, ProductoPricing
from tests.integration.test_productos_tienda_orden import (  # noqa: F401  (fixtures)
    _guard_incompatible_raw_sql,
    costo_si_lista,
    pytestmark,
)

ENDPOINT = "/api/productos/tienda?page=1&page_size=50"

PROMO = {
    "mla": "MLA100",
    "promotion_id": "P-ACT",
    "promotion_type": "DEAL",
    "status": "started",
    "application_status": "active",
    "name": "Hot Sale",
    "price": 90000.0,
    "original_price": 100000.0,
    "start_date": "2026-12-20T00:00:00+00:00",
    "finish_date": "2026-12-27T00:00:00+00:00",
    "payload": {},
    "nuestro_markup": 12.5,
    "markup_sell_in_out": None,
}


def _producto(db, item_id: int):
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"C{item_id}",
            descripcion=f"Producto {item_id}",
            marca="ASUS",
            categoria="NOTEBOOKS",
            costo=10.0,
            moneda_costo="ARS",
            iva=21.0,
            envio=0.0,
            stock=1,
            activo=True,
        )
    )
    db.flush()
    db.add(ProductoPricing(item_id=item_id, precio_lista_ml=100000.0))
    db.flush()


def test_each_row_carries_its_clasica_active_promotions(client, auth_headers, db):
    _guard_incompatible_raw_sql(db)
    _producto(db, 9201)
    _producto(db, 9202)

    with patch(
        "app.api.endpoints.productos_listing.promos_clasica_activas_por_item", return_value={9201: [PROMO]}
    ) as lectura:
        response = client.get(ENDPOINT, headers=auth_headers)

    assert response.status_code == 200, response.text
    filas = {p["item_id"]: p for p in response.json()["productos"]}
    [promo] = filas[9201]["promos_clasica_activas"]
    assert {key: promo[key] for key in PROMO} == PROMO
    assert filas[9202]["promos_clasica_activas"] == []
    assert lectura.call_count == 1


def test_prices_are_numbers_like_the_panels_never_text(client, auth_headers, db):
    """The mirror's NUMERIC columns come as Decimal: the row carries them as numbers, as the panel's schema does."""
    _guard_incompatible_raw_sql(db)
    _producto(db, 9203)
    crudo = {**PROMO, "price": Decimal("90000.00"), "original_price": Decimal("90000.00"), "updated_at": None}

    with patch("app.api.endpoints.productos_listing.promos_clasica_activas_por_item", return_value={9203: [crudo]}):
        response = client.get(ENDPOINT, headers=auth_headers)

    assert response.status_code == 200, response.text
    [promo] = next(p for p in response.json()["productos"] if p["item_id"] == 9203)["promos_clasica_activas"]
    assert promo["price"] == 90000.0 and isinstance(promo["price"], float)
    assert promo["original_price"] == 90000.0 and isinstance(promo["original_price"], float)
