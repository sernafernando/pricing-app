"""buscar-en-tabla S1/S2: `GET /api/ml-publications/view/items/find` and `/products/find` -- where the rows matching a
text sit in the WHOLE current list (every page), under the list's own filters, sort and permissions, so the page jumps
to them instead of filtering. Same harness and data as the export's (`test_ml_publications_view_export.py`)."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

import pytest

from app.routers import ml_publications_view
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import GANANCIA, VER
from tests.routers.test_ml_publications_view_kpis import METRICAS
from tests.routers.test_ml_publications_view_export import ITEMS, PRODUCTS, listed, sold  # noqa: F401
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401

pytestmark = pytest.mark.postgres

ITEMS_FIND = "/api/ml-publications/view/items/find"
PRODUCTS_FIND = "/api/ml-publications/view/products/find"


def found(client, headers, url, **params) -> dict:
    response = client.get(url, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def positions_in(order: list, keys: set) -> list[dict]:
    return [{"index": i, "key": str(key)} for i, key in enumerate(order) if str(key) in keys]


class TestItemsFind:
    def test_the_positions_of_the_matches_in_the_list_order(self, client, sold, db, rol_admin, admin_auth_headers):
        grant(db, rol_admin, VER)
        order = listed(client, admin_auth_headers, ITEMS, "item_id", orden="titulo", dir="desc")

        # "router" is the description of the product linked to MLA1 and MLA3: the list's own search grammar.
        body = found(client, admin_auth_headers, ITEMS_FIND, find="router", orden="titulo", dir="desc")

        assert body == {"total": 2, "matches": positions_in(order, {"MLA1", "MLA3"})}

    def test_the_list_filters_are_kept(self, client, sold, db, rol_admin, admin_auth_headers):
        grant(db, rol_admin, VER)
        order = listed(client, admin_auth_headers, ITEMS, "item_id", estado="active")

        body = found(client, admin_auth_headers, ITEMS_FIND, find="router", estado="active")

        assert body == {"total": 1, "matches": positions_in(order, {"MLA1"})}  # MLA3 is paused

    def test_an_mla_is_found_by_its_id(self, client, sold, db, rol_admin, admin_auth_headers):
        grant(db, rol_admin, VER)
        order = listed(client, admin_auth_headers, ITEMS, "item_id")

        assert found(client, admin_auth_headers, ITEMS_FIND, find="MLA4")["matches"] == positions_in(order, {"MLA4"})

    def test_the_answer_is_bounded(self, client, sold, db, rol_admin, admin_auth_headers, monkeypatch):
        grant(db, rol_admin, VER)
        monkeypatch.setattr(ml_publications_view, "FIND_MAX_MATCHES", 1)

        body = found(client, admin_auth_headers, ITEMS_FIND, find="router")

        assert body["total"] == 2 and len(body["matches"]) == 1

    @pytest.mark.parametrize("url", [ITEMS_FIND, PRODUCTS_FIND])
    @pytest.mark.parametrize("text", ["", "   "])
    def test_an_empty_text_is_422(self, client, sold, db, rol_admin, admin_auth_headers, url, text):
        # Blank text is no search at all: it would match every row.
        grant(db, rol_admin, VER)
        assert client.get(url, headers=admin_auth_headers, params={"find": text}).status_code == 422

    def test_without_ver_is_403(self, client, pg, db, rol_ventas, auth_headers):
        assert client.get(ITEMS_FIND, headers=auth_headers, params={"find": "x"}).status_code == 403


class TestProductsFind:
    def test_the_positions_of_the_matching_products(self, client, sold, db, rol_admin, admin_auth_headers):
        grant(db, rol_admin, VER)
        # Default sort without ml_metricas.ver: the name -- Antena (78), Router AX (77), Sin producto.
        assert found(client, admin_auth_headers, PRODUCTS_FIND, find="ubiquiti") == {
            "total": 1,
            "matches": [{"index": 0, "key": "78"}],
        }
        # A product matches through its publications too: "Delta" is MLA1's title, linked to 77.
        assert found(client, admin_auth_headers, PRODUCTS_FIND, find="delta")["matches"] == [{"index": 1, "key": "77"}]

    def test_follows_the_requested_sort(self, client, sold, db, rol_admin, admin_auth_headers):
        grant(db, rol_admin, VER)
        order = listed(client, admin_auth_headers, PRODUCTS, "key", orden="titulo", dir="desc")

        body = found(client, admin_auth_headers, PRODUCTS_FIND, find="router", orden="titulo", dir="desc")

        assert body["matches"] == positions_in(order, {"77"})

    def test_without_ver_is_403(self, client, pg, db, rol_ventas, auth_headers):
        assert client.get(PRODUCTS_FIND, headers=auth_headers, params={"find": "x"}).status_code == 403


class TestLimitedPermissions:
    """The finds keep the lists' own permission checks: what the list refuses to sort by, the find refuses too."""

    @pytest.mark.parametrize(("url", "orden"), [(ITEMS_FIND, "markup"), (PRODUCTS_FIND, "markup_30d")])
    def test_a_margin_sort_without_ver_ganancia_is_403(
        self, client, sold, db, rol_admin, admin_auth_headers, url, orden
    ):
        grant(db, rol_admin, VER, METRICAS)

        response = client.get(url, headers=admin_auth_headers, params={"find": "router", "orden": orden})

        assert response.status_code == 403
        assert GANANCIA in response.json()["error"]["message"]

    @pytest.mark.parametrize("url", [ITEMS_FIND, PRODUCTS_FIND])
    def test_a_metric_sort_without_ml_metricas_ver_is_403(self, client, sold, db, rol_admin, admin_auth_headers, url):
        grant(db, rol_admin, VER, GANANCIA)

        response = client.get(url, headers=admin_auth_headers, params={"find": "router", "orden": "facturado_30d"})

        assert response.status_code == 403
        assert METRICAS in response.json()["error"]["message"]
