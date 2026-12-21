"""
`GET /api/productos/tienda` carries, per product, the promotion that set its Clásica price (`promos_clasica_activas`,
with the Publicaciones ML panel's detail), which Precio Clásica shows in place of the best offer across listings
(owner 21/12). Without one the field is empty, never another listing's promotion.
"""

# ruff: noqa: F811 -- the fixtures are imported from the Tienda order tests and used by name

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.models.publicacion_ml import PublicacionML
from app.services import tienda_promo_clasica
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


def test_only_the_promo_that_set_the_clasica_price_reaches_the_row(client, auth_headers, db):
    """Prod 21/12 (RE200): Precio Clásica $45.105 showed "PREMIUM DICIEMBRE" $53.000 over $71.031. The row carries the
    promotion `producto_precio_origen` names for `precio_lista_ml`, only at the Clásica price; a manual Clásica price
    shows nothing even when the Clásica and Premium listings run a SELLER_CAMPAIGN."""
    _guard_incompatible_raw_sql(db)
    _producto(db, 9204)  # origin = promo P-CLASICA on its Clásica listing
    _producto(db, 9205)  # origin = manual
    for item_id in (9204, 9205):
        db.query(ProductoPricing).filter_by(item_id=item_id).update({"precio_lista_ml": 45105.0})
        db.add(PublicacionML(mla=f"MLA{item_id}1", item_id=item_id, pricelist_id=4, activo=True))
        db.add(PublicacionML(mla=f"MLA{item_id}2", item_id=item_id, pricelist_id=17, activo=True))
    db.add(
        ProductoPrecioOrigen(
            item_id=9204, column_key="precio_lista_ml", origen="promo", promo_id="P-CLASICA", mla="MLA92041"
        )
    )
    db.add(ProductoPrecioOrigen(item_id=9205, column_key="precio_lista_ml", origen="manual"))
    db.flush()

    def _row(mla, promotion_id, price, original):
        return {
            **PROMO,
            "mla": mla,
            "promotion_id": promotion_id,
            "promotion_type": "SELLER_CAMPAIGN",
            "price": price,
            "original_price": original,
            "name": promotion_id,
        }

    mirror = {
        "MLA92041": [
            _row("MLA92041", "C-PREMIUM-DIC", 53000.0, 71031.0),
            _row("MLA92041", "P-CLASICA", 45105.0, 47180.0),
        ],
        "MLA92042": [_row("MLA92042", "C-PREMIUM-DIC", 53000.0, 71031.0)],
        "MLA92051": [_row("MLA92051", "C-PREMIUM-DIC", 53000.0, 71031.0)],
    }
    leidas = []

    def _fetch(mlas):
        leidas.append(list(mlas))
        return {mla: [dict(row) for row in mirror.get(mla, [])] for mla in mlas if mla in mirror}

    with (
        patch.object(tienda_promo_clasica, "fetch_display_promotions_for_mlas", side_effect=_fetch),
        patch.object(tienda_promo_clasica, "resolver_contextos_promos", return_value={}),
        patch.object(tienda_promo_clasica, "stores_por_mla", return_value={}),
        patch.object(tienda_promo_clasica, "resolver_sell_in_out_para_mlas", return_value=None),
        patch.object(tienda_promo_clasica, "enriquecer_markup_por_promo", return_value=None),
    ):
        response = client.get(ENDPOINT, headers=auth_headers)

    assert response.status_code == 200, response.text
    filas = {p["item_id"]: p for p in response.json()["productos"]}
    [promo] = filas[9204]["promos_clasica_activas"]
    assert (promo["promotion_id"], promo["price"], promo["original_price"]) == ("P-CLASICA", 45105.0, 47180.0)
    assert filas[9205]["promos_clasica_activas"] == []
    assert leidas == [["MLA92041"]]
