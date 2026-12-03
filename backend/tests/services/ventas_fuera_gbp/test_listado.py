"""`ventas_fuera_gbp.listado.filas_listado`: the live listings page by rows (a combo is one row) and read the SQL's
lines lazily, stopping once the page is full, so a page never materializes the whole period (GGA review of #2445).

Invented data.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Iterator

from app.services.ventas_fuera_gbp.listado import filas_listado

_it = iter(range(1, 10_000))


def _linea(ct: int, orden: int, item: int, precio: str, *, fecha: datetime, grupo: bool = False, costo_gbp="100"):
    p = Decimal(precio)
    it = next(_it)
    return {
        "id_operacion": it,
        "fecha": fecha,
        "ct_transaction": ct,
        "it_transaction": it,
        "it_order": orden,
        "item_id": item,
        "cantidad": Decimal(1),
        "it_price": p,
        "monto_unitario": p,
        "monto_total": p,
        "en_grupo": grupo,
        "it_priceofcost": Decimal(costo_gbp),
        "es_item_combo": False,
        "costo_unitario": Decimal(10),
        "costo_total": Decimal(10),
        "signo": 1,
        "iva_porcentaje": Decimal(21),
    }


def _documentos() -> list[dict]:
    """Three documents, newest first, in the SQL's order (document by document): a combo of 3 lines, then 2 plain
    documents of 1 line each."""
    combo = [
        _linea(30, 1, 900, "0", fecha=datetime(2026, 11, 3), grupo=True, costo_gbp="0"),
        _linea(30, 2, 11, "600", fecha=datetime(2026, 11, 3), grupo=True),
        _linea(30, 3, 12, "400", fecha=datetime(2026, 11, 3), grupo=True),
    ]
    return combo + [
        _linea(20, 1, 13, "50", fecha=datetime(2026, 11, 2)),
        _linea(10, 1, 14, "70", fecha=datetime(2026, 11, 1)),
    ]


def _contando(lineas: list[dict], leidas: list[int]) -> Iterator[dict]:
    for linea in lineas:
        leidas.append(linea["it_transaction"])
        yield linea


def test_a_page_stops_reading_lines_once_it_is_full() -> None:
    lineas = _documentos()
    leidas: list[int] = []

    filas = filas_listado(_contando(lineas, leidas), limit=1, offset=0)

    assert [f["precio_final_sin_iva"] for f in filas] == [Decimal(1000)]
    # the combo's 3 lines plus the first line of the next document (which tells the combo is complete); never the last
    assert len(leidas) == 4


def test_pages_are_by_rows_and_a_combo_is_one_row() -> None:
    lineas = _documentos()

    assert [f["precio_final_sin_iva"] for f in filas_listado(iter(lineas), limit=10, offset=0)] == [
        Decimal(1000),
        Decimal(50),
        Decimal(70),
    ]
    assert [f["precio_final_sin_iva"] for f in filas_listado(iter(lineas), limit=1, offset=1)] == [Decimal(50)]


def test_a_line_repeated_by_a_join_counts_once() -> None:
    lineas = _documentos()
    doble = lineas[:4] + [dict(lineas[3])] + lineas[4:]

    assert [f["precio_final_sin_iva"] for f in filas_listado(iter(doble), limit=10, offset=0)] == [
        Decimal(1000),
        Decimal(50),
        Decimal(70),
    ]
