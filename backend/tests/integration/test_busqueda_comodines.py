"""The product search takes `%` and `_` as plain characters, not as SQL LIKE wildcards.

Found verifying buscar-en-tabla (#2523): the Tienda search (and the in-table find, which reuses it) and the Productos
"contains" search put the typed text inside `LIKE '%...%'` unescaped, so "100%" also found "1000" and "A_B" also found
"AXB". Invented data.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest

from app.models.producto import ProductoERP, ProductoPricing
from app.services.tienda_filtros import FiltrosTienda, aplicar_filtros_tienda
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)
from tests.integration.test_productos_listing_item_ids import _guard_incompatible_raw_sql

import app.models.item_cost_list_history  # noqa: F401
import app.models.commercial_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
import app.models.precio_gremio_override  # noqa: F401

pytestmark = pytest.mark.usefixtures("costo_si_lista")

PORCENTAJE, MIL, GUION_BAJO, EQUIS = 9701, 9702, 9703, 9704
NOMBRES = {
    PORCENTAJE: "ALGODON 100% PURO",
    MIL: "ALGODON 1000 PURO",
    GUION_BAJO: "TINTA A_B",
    EQUIS: "TINTA AXB",
}


@pytest.fixture(autouse=True)
def _ventas_ve_productos(grant_permiso, rol_ventas):
    grant_permiso(rol_ventas, "productos.ver")


@pytest.fixture()
def productos(db) -> None:
    for item_id, descripcion in NOMBRES.items():
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"COM-{item_id}",
                descripcion=descripcion,
                marca="MARCA",
                costo=100.0,
                moneda_costo="ARS",
                iva=21.0,
                activo=True,
                envio=0.0,
            )
        )
        db.flush()
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=1000.0))
    db.flush()


CASOS = [("100%", {PORCENTAJE}), ("A_B", {GUION_BAJO})]


@pytest.mark.parametrize(("texto", "esperados"), CASOS)
def test_the_tienda_search_takes_percent_and_underscore_literally(db, productos, texto, esperados) -> None:
    query = aplicar_filtros_tienda(db.query(ProductoERP), db, FiltrosTienda(search=texto))

    assert {p.item_id for p in query.all()} & set(NOMBRES) == esperados


@pytest.mark.parametrize(("texto", "esperados"), CASOS)
def test_the_productos_search_takes_percent_and_underscore_literally(
    client, auth_headers, db, productos, texto, esperados
) -> None:
    _guard_incompatible_raw_sql(db)

    response = client.get(f"/api/productos?page=1&page_size=50&search={quote(texto)}", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert {p["item_id"] for p in response.json()["productos"]} & set(NOMBRES) == esperados


def test_a_plain_search_still_finds_by_contains(db, productos) -> None:
    query = aplicar_filtros_tienda(db.query(ProductoERP), db, FiltrosTienda(search="algodon"))

    assert {p.item_id for p in query.all()} & set(NOMBRES) == {PORCENTAJE, MIL}


@pytest.mark.parametrize(("texto", "esperados"), CASOS)
def test_the_precios_listas_search_takes_percent_and_underscore_literally(
    client, auth_headers, db, productos, texto, esperados
) -> None:
    response = client.get(
        f"/api/productos/precios-listas?page=1&page_size=50&search={quote(texto)}", headers=auth_headers
    )

    assert response.status_code == 200, response.text
    assert {p["item_id"] for p in response.json()["productos"]} & set(NOMBRES) == esperados


@pytest.mark.parametrize(
    ("texto", "esperados"),
    [
        # The desc: operator ("contains" over the description).
        ("desc:100%", {PORCENTAJE}),
        ("desc:A_B", {GUION_BAJO}),
        # *x / x*: the user's own `*` stays the wildcard; `%` and `_` in the rest are literal.
        ("*A_B", {GUION_BAJO}),
        ("ALGODON 100%*", {PORCENTAJE}),
    ],
)
def test_the_productos_operators_take_percent_and_underscore_literally(
    client, auth_headers, db, productos, texto, esperados
) -> None:
    _guard_incompatible_raw_sql(db)

    response = client.get(f"/api/productos?page=1&page_size=50&search={quote(texto)}", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert {p["item_id"] for p in response.json()["productos"]} & set(NOMBRES) == esperados


@pytest.mark.parametrize(("texto", "esperados"), [("*PURO", {PORCENTAJE, MIL}), ("TINTA*", {GUION_BAJO, EQUIS})])
def test_the_star_wildcard_still_works(client, auth_headers, db, productos, texto, esperados) -> None:
    _guard_incompatible_raw_sql(db)

    response = client.get(f"/api/productos?page=1&page_size=50&search={quote(texto)}", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert {p["item_id"] for p in response.json()["productos"]} & set(NOMBRES) == esperados
