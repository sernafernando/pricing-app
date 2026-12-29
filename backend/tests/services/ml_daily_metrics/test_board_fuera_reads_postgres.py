# ruff: noqa: F811 -- the imported pytest fixtures are test parameters
"""Each statement that joins the rows the board keeps with the por fuera documents reads those documents ONCE (owner
29/12: "cada vez que elegís un filtro tarda largos segundos").

The kept rows live in a temporary table: without statistics of its join keys (`board.MEMBER_STATS`) the planner took
`mla = 'fuera'` for one row and built the documents again for every product sold (prod: 9.7 of the 12.4 seconds of
canal=fuera). The count of real executions is pinned, never a time.

Every document, product and amount is INVENTED."""

from __future__ import annotations

from typing import Any, Dict, Iterator, List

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


def _nodes(plan: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    yield plan
    for child in plan.get("Plans", ()):
        yield from _nodes(child)


@pytest.fixture()
def document_reads(conn) -> Iterator[List[int]]:
    """How many times each statement that joins the kept rows with the documents built those documents."""
    reads: List[int] = []

    def after(_conn, cursor, statement, parameters, _context, _many) -> None:
        if (
            "board_members" not in statement
            or "fuera_docs" not in statement
            or not statement.startswith(("SELECT", "WITH"))
        ):
            return
        explain = cursor.connection.cursor()
        explain.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters)
        plan = explain.fetchone()[0][0]["Plan"]
        explain.close()
        # The documents' VAT sums are window functions: their node runs once per read of the documents.
        reads.append(max(node["Actual Loops"] for node in _nodes(plan) if node["Node Type"] == "WindowAgg"))

    event.listen(conn, "after_cursor_execute", after)
    yield reads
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
def test_the_documents_are_read_once_whatever_the_products_kept(client, db, document_reads, url, filters, unknown):
    _seed(db)

    body = _get(client, url, **filters)

    assert body["kpis"]["venta_desconocida_lineas"] == unknown
    assert document_reads and set(document_reads) == {1}
