"""
`GET /api/productos/tienda?item_ids=` lists exactly the given products, with Tienda's own figures.

The Notebooks and PCs views of Tienda (catalogo-notebooks-pcs L5) list their rows from `/catalogo-equipos` and ask
Tienda's listing for those products by id, so prices, price with OS and the cost/markup permissions are Tienda's own.
"""

# ruff: noqa: F811 -- the fixtures are imported from the Tienda order tests and used by name

from __future__ import annotations

from tests.integration.test_productos_tienda_orden import (  # noqa: F401  (fixtures)
    _guard_incompatible_raw_sql,
    _ids,
    catalogo,
    costo_si_lista,
    pytestmark,
)

ENDPOINT = "/api/productos/tienda?page=1&page_size=50"


def test_lists_exactly_the_given_products(client, auth_headers, db, catalogo):
    _guard_incompatible_raw_sql(db)
    chosen = sorted(p.item_id for p in catalogo[:2])

    response = client.get(f"{ENDPOINT}&item_ids={','.join(map(str, chosen))}", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert sorted(_ids(response)) == chosen
    assert response.json()["total"] == 2


def test_without_item_ids_the_listing_is_unchanged(client, auth_headers, db, catalogo):
    _guard_incompatible_raw_sql(db)

    response = client.get(ENDPOINT, headers=auth_headers)

    assert response.status_code == 200, response.text
    assert sorted(_ids(response)) == sorted(p.item_id for p in catalogo)


def test_a_malformed_item_ids_is_a_422(client, auth_headers, db, catalogo):
    _guard_incompatible_raw_sql(db)

    response = client.get(f"{ENDPOINT}&item_ids=1,x", headers=auth_headers)

    assert response.status_code == 422
    assert "item_ids inválido" in response.text
