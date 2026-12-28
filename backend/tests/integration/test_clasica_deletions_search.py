"""The search of the deleted Clásica prices list (owner 28/12: "es imposible buscar un precio de clásica borrado sin
tener un buscador"): by code/EAN, name and brand, on the server, with its own total and pages. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.clasica_auto_delete import ClasicaPriceDeletion
from app.models.producto import ProductoERP, TipoMoneda

URL = "/api/clasica-auto-delete/deletions"
NOW = datetime(2026, 12, 24, 9, 30, tzinfo=UTC)


@pytest.fixture()
def deletions(db, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "productos.editar_precio_clasica")
    products = [
        (1, "7790000000017", "Cámara IP domo", "ACME"),
        (2, "7790000000024", "Router doble banda", "ACME"),
        (3, "7790000000031-1TWH", "Notebook 14 pulgadas", "GLOBEX"),
    ]
    for item_id, codigo, descripcion, marca in products:
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=codigo,
                descripcion=descripcion,
                marca=marca,
                costo=1000.0,
                moneda_costo=TipoMoneda.ARS,
                iva=21.0,
            )
        )
        db.flush()  # the product first: the deletion points at it
        db.add(_deletion(item_id, NOW - timedelta(days=item_id)))
    # An older deletion of product 1, already restored.
    db.add(_deletion(1, NOW - timedelta(days=30), restored_at=NOW - timedelta(days=29)))
    db.commit()


def _deletion(item_id: int, at: datetime, restored_at: datetime | None = None) -> ClasicaPriceDeletion:
    return ClasicaPriceDeletion(
        item_id=item_id,
        deleted_at=at,
        restored_at=restored_at,
        source="auto",
        action="delete",
        reasons=["unchanged"],
        precio_lista_ml=1500.0,
    )


def _search(client, headers, **params) -> tuple[int, list[int]]:
    response = client.get(URL, params=params, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["total"], [item["item_id"] for item in body["items"]]


@pytest.mark.usefixtures("deletions")
class TestDeletionsSearch:
    @pytest.mark.parametrize(
        ("search", "found"),
        [
            ("7790000000017", [1]),
            ("0000031", [3]),
            ("ean:7790000000024", [2]),
            ("codigo:7790000000031-1TWH", [3]),
            ("codigo:7790000000031", []),  # the whole code, as "Ver borrados" asks
            ("router", [2]),
            ("acme", [1, 2]),
            ("marca:globex", [3]),
            ("note*", [3]),
            ("  router  ", [2]),
            ("nothing like this", []),
            ("   ", [1, 2, 3]),
        ],
    )
    def test_it_finds_by_code_name_and_brand(self, client, auth_headers, search, found):
        assert _search(client, auth_headers, search=search) == (len(found), found)

    def test_the_total_and_the_pages_are_those_of_the_search(self, client, auth_headers):
        assert _search(client, auth_headers, search="acme", page=2, page_size=1) == (2, [2])

    def test_with_the_filter_off_it_finds_restored_ones_too(self, client, auth_headers):
        assert _search(client, auth_headers, search="7790000000017") == (1, [1])
        assert _search(client, auth_headers, search="7790000000017", only_active=False) == (2, [1, 1])
