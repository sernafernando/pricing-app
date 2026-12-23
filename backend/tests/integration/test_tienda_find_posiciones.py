"""The Tienda in-table find (`GET /productos/tienda/find`) answers each match's position in the WHOLE list, and its work
is bounded: the database numbers the list in its own order and returns only the matching rows' positions, at most
`FIND_MAX_MATCHES` of them; `total` still counts every match. Invented data (the six products of the sort tests).
"""

from __future__ import annotations

import pytest
from sqlalchemy import event

from app.api.endpoints import productos_listing
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.integration.test_productos_tienda_orden import ALL_IDS, _guard_incompatible_raw_sql, catalogo  # noqa: F401

pytestmark = pytest.mark.usefixtures("ve_tienda", "costo_si_lista", "catalogo")

ORDENES = [("codigo", "asc"), ("codigo", "desc"), ("stock", "desc"), ("stock", "asc"), (None, None)]


def _listado(client, headers, campo, direccion) -> list[int]:
    orden = f"&orden_campos={campo}&orden_direcciones={direccion}" if campo else ""
    response = client.get(f"/api/productos/tienda?page=1&page_size=50{orden}", headers=headers)
    assert response.status_code == 200, response.text
    return [p["item_id"] for p in response.json()["productos"]]


def _hallado(client, headers, find, campo=None, direccion=None) -> dict:
    orden = f"&orden_campos={campo}&orden_direcciones={direccion}" if campo else ""
    response = client.get(f"/api/productos/tienda/find?find={find}{orden}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("campo, direccion", ORDENES)
def test_each_position_is_the_products_index_in_the_list(client, auth_headers, db, campo, direccion):
    _guard_incompatible_raw_sql(db)
    listado = _listado(client, auth_headers, campo, direccion)

    hallado = _hallado(client, auth_headers, "Producto", campo, direccion)

    assert hallado["total"] == len(ALL_IDS)
    assert [(m["index"], int(m["key"])) for m in hallado["matches"]] == list(enumerate(listado))


@pytest.mark.parametrize("campo, direccion", ORDENES)
def test_a_partial_match_keeps_its_place_among_the_whole_list(client, auth_headers, db, campo, direccion):
    _guard_incompatible_raw_sql(db)
    listado = _listado(client, auth_headers, campo, direccion)

    hallado = _hallado(client, auth_headers, "P-03", campo, direccion)

    assert hallado == {"total": 1, "matches": [{"index": listado.index(104), "key": "104"}]}


def test_over_the_cap_the_first_positions_are_answered_and_total_counts_them_all(client, auth_headers, db, monkeypatch):
    _guard_incompatible_raw_sql(db)
    monkeypatch.setattr(productos_listing, "FIND_MAX_MATCHES", 2)
    listado = _listado(client, auth_headers, "codigo", "desc")

    hallado = _hallado(client, auth_headers, "Producto", "codigo", "desc")

    assert hallado["total"] == len(ALL_IDS)
    assert [(m["index"], int(m["key"])) for m in hallado["matches"]] == list(enumerate(listado))[:2]


def test_no_match_is_an_empty_answer(client, auth_headers, db):
    _guard_incompatible_raw_sql(db)

    assert _hallado(client, auth_headers, "ZZZ-NADA") == {"total": 0, "matches": []}


def test_no_statement_brings_the_whole_list_to_python(client, auth_headers, db):
    """The work is bounded: every read of the products is the count (an aggregate) or the matches' positions under a
    LIMIT (the cap and one more), never the list's ids unbounded, as the find did before (two such reads)."""
    _guard_incompatible_raw_sql(db)
    engine = db.get_bind()
    statements: list[str] = []

    def capturar(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()).lower())

    event.listen(engine, "before_cursor_execute", capturar)
    try:
        hallado = _hallado(client, auth_headers, "Producto", "codigo", "asc")
    finally:
        event.remove(engine, "before_cursor_execute", capturar)

    assert hallado["total"] == len(ALL_IDS)
    lecturas = [s for s in statements if s.startswith("select") and "productos_erp" in s]
    assert lecturas, "the find read no product"
    unbounded = [s for s in lecturas if not s.startswith("select count(") and " limit " not in s]
    assert unbounded == []
