# ruff: noqa: F811 -- the imported pytest fixtures are test parameters
"""A board request builds the por fuera documents ONCE, whatever the products sold and the figures asked (owner 29/12:
"cada vez que elegís un filtro tarda largos segundos").

Building them (window sums, sellers, combos, shipments) is most of each por fuera read. The planner used to do it again
for every product sold (prod: 9.7 of the 12.4 seconds of canal=fuera), and about ten statements of a request each did
it once more. They are now a table of the request (`board.FUERA_TABLE`). Real reads are counted, never a time.

Every document, product and amount is INVENTED."""

from __future__ import annotations

from typing import Iterator, List

import pytest
from sqlalchemy import event, text

from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    URL,
    _env,
    _get,
    client,
    conn,
    db,
    fuera_engine,
)

pytestmark = pytest.mark.postgres

PRODUCTS = 60


def _seed(db) -> None:
    """60 products of two brands, each sold once with a legal VAT rate, plus one unresolved freight per 20 documents
    whose rate is no legal one: 3 lines with an unknown Venta."""
    db.execute(
        text(
            "INSERT INTO productos_erp (item_id, codigo, descripcion, marca, categoria, subcategoria_id, stock, iva) "
            "SELECT 700000 + i, 'DEMO-' || i, 'Producto ' || i, CASE WHEN i % 2 = 0 THEN 'MarcaUno' ELSE 'MarcaDos' END,"
            " 'Cat', 1, 5, 21 FROM generate_series(1, :n) AS i"
        ),
        {"n": PRODUCTS},
    )
    db.execute(
        text(
            "INSERT INTO ventas_fuera_operaciones (origen, empresa, vendedor, cliente, tipo, letra, punto_venta, numero,"
            " fecha, importe, saldo, total_lineas, recargo_financiero) "
            "SELECT 'pdf', 'EMPRESA EJEMPLO SA', 'Vendedor Uno', 'CLIENTE EJEMPLO', 'Fc', 'A', 9, 60000 + i, "
            "DATE '2026-09-01' + i % 28, CASE WHEN i % 20 = 0 THEN 2000 ELSE 1210 END, 0, 1000, 0 "
            "FROM generate_series(1, :n) AS i"
        ),
        {"n": PRODUCTS},
    )
    db.execute(
        text(
            "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, item_id, articulo, cantidad, moneda, "
            "precio, precio_costo, precio_costo_pp) "
            "SELECT id, 1, 700000 + numero - 60000, 'Articulo', 1, 'ARS', 1000, 800, 800 FROM ventas_fuera_operaciones "
            "UNION ALL "
            "SELECT id, 2, NULL, 'Flete Ejemplo', 1, 'ARS', 700, 0, 0 FROM ventas_fuera_operaciones "
            "WHERE numero % 20 = 0"
        )
    )
    for table in ("productos_erp", "ventas_fuera_operaciones", "ventas_fuera_operacion_lineas"):
        db.execute(text(f"ANALYZE {table}"))


@pytest.fixture()
def builds(conn) -> Iterator[List[str]]:
    """The statements that build the documents from their tables."""
    found: List[str] = []

    def after(_conn, _cursor, statement, _parameters, _context, _many) -> None:
        if "fuera_todas" in statement:
            found.append(statement)

    event.listen(conn, "after_cursor_execute", after)
    yield found
    event.remove(conn, "after_cursor_execute", after)


@pytest.mark.parametrize(
    ("url", "filters", "unknown"),
    [
        (URL, {"canal": "fuera"}, 3),
        (URL, {"canal": "todo"}, 3),
        (URL, {"canal": "fuera", "marcas": "MarcaUno"}, 0),
        (f"{URL}/ranking-marcas", {"canal": "fuera", "sort": "operations", "sort_dir": "desc"}, 3),
    ],
)
def test_the_documents_are_built_once_per_request(client, db, builds, url, filters, unknown):
    _seed(db)

    body = _get(client, url, **filters)

    assert body["kpis"]["venta_desconocida_lineas"] == unknown
    assert len(builds) == 1
    assert builds[0].startswith("CREATE TEMPORARY TABLE board_fuera_docs")


def test_the_ml_view_never_reads_them(client, db, builds):
    _seed(db)
    _get(client, URL, canal="ml")
    assert builds == []


def test_the_kept_rows_have_statistics_of_what_joins_them_with_the_documents(client, db, conn):
    """Without them the planner reads the documents once per product sold; the ML view has no such join."""
    _seed(db)
    analyzed: List[str] = []

    def after(_conn, _cursor, statement, _parameters, _context, _many) -> None:
        if statement.startswith("ANALYZE board_members"):
            analyzed.append(statement.split(" ", 2)[2])

    event.listen(conn, "after_cursor_execute", after)
    try:
        for canal, columns in (
            ("fuera", "(store_id, product, mla)"),
            ("todo", "(store_id, product, mla)"),
            ("ml", "(store_id)"),
        ):
            analyzed.clear()
            _get(client, URL, canal=canal)
            assert analyzed and set(analyzed) == {columns}, canal
    finally:
        event.remove(conn, "after_cursor_execute", after)
