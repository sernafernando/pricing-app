"""The rows of the live GBP listings (`GET /ventas-fuera-ml`, `GET /ventas-tienda-nube`): their SQL reads one row per
eligible GBP line, and the shared rule (`lineas`) turns the lines into rows, so a listing shows the same rows and
amounts as the stored metrics of its channel: a combo is ONE row at the combo price (its own line describes it), a $0
line outside any combo stays $0 (live-GBP study §8).

A line here is a mapping with the listing's columns plus the rule's (`ct_transaction`, `it_transaction`, `it_order`,
`item_id`, `cantidad`, `it_price`, `monto_unitario`, `monto_total`, `en_grupo`, `it_priceofcost`, `es_item_combo`,
`costo_unitario`, `costo_total`) and `signo` (+1 sale, -1 credit note). The listing's amounts are signed, as before;
the markup is a fraction (precio / costo - 1), none for a credit note or without a positive cost.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from app.services.ventas_fuera_gbp.lineas import FilaVenta, filas_de_documento

# The rule's own columns: they are not listing columns.
_COLUMNAS_REGLA = (
    "ct_transaction",
    "it_transaction",
    "it_order",
    "item_id",
    "it_price",
    "monto_unitario",
    "monto_total",
    "en_grupo",
    "it_priceofcost",
    "es_item_combo",
    "costo_unitario",
    "costo_total",
    "signo",
)


def _fila(fila: FilaVenta) -> dict:
    linea = fila.linea
    signo = Decimal(linea.signo)
    iva = Decimal(linea.iva_porcentaje)
    monto = fila.monto_total
    costo = fila.costo_total
    salida = {k: v for k, v in vars(linea).items() if k not in _COLUMNAS_REGLA}
    salida.update(
        cantidad=Decimal(linea.cantidad) * signo,
        precio_unitario_sin_iva=(fila.monto_unitario or Decimal(0)) * signo,
        precio_final_sin_iva=monto * signo,
        monto_iva=monto * iva / 100 * signo,
        precio_final_con_iva=monto * (1 + iva / 100) * signo,
        costo_pesos_sin_iva=None if costo is None else Decimal(costo) * signo,
        markup=None if signo < 0 or costo is None or costo == 0 else monto / Decimal(costo) - 1,
    )
    return salida


def filas_listado(lineas: Iterable[Mapping[str, Any]], limit: int, offset: int) -> list[dict]:
    """The listing's rows `offset .. offset + limit` of `lineas`, paged by rows: a combo's components are never rows,
    so they never fill a page. One line per `it_transaction` (the JOINs may fan out).

    `lineas` must come document by document, newest document first (the listings' SQL orders by date, document and
    line). They are read lazily, and reading stops at the first line of the document after the page is full, so a
    page never materializes the whole period."""
    hasta = offset + limit
    filas: list[FilaVenta] = []
    vistas: set[int] = set()
    documento: list[SimpleNamespace] = []
    for linea in lineas:
        if documento and linea["ct_transaction"] != documento[0].ct_transaction:
            filas.extend(filas_de_documento(documento))
            documento = []
            if len(filas) >= hasta:
                break
        if linea["id_operacion"] not in vistas:
            vistas.add(linea["id_operacion"])
            documento.append(SimpleNamespace(**linea))
    if documento:
        filas.extend(filas_de_documento(documento))
    return [_fila(f) for f in filas[offset:hasta]]
