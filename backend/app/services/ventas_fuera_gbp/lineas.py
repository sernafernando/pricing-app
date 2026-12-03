"""How the GBP lines of a sale become rows of a sales table (live-GBP study §8, slice 1; reused by the live loader).

Owner (L0212-gbp-9 f): "una sola línea. ya hablamos que los combos son entidades a la hora de la venta."

- A combo is ONE row: keyed and described by the combo's own line (the combo item), its amount the sum of its own
  lines' qty x price (= the combo price), its cost the sum of its components' cost (owner L19: the breakdown came with
  the sale, so the combo itself is not costed again), NULL when any component's cost is unknown (interface §7). A
  combo line with no component after it is costed on its own.
- Every other line is a row of its own, with its own amount and cost: a $0 line stays $0.
- Nothing comes from `it_isassociationgroup` beyond "this line is part of a combo block": it is a Boolean in prod, not
  a group id (study §8.2).

How GBP marks a combo (read-only in prod, 2026-12-02, every por fuera document since 2025-01-01): the combo's lines
have `it_isassociationgroup` true and come in `it_order`. The combo's own line comes first, names the combo item (in
`it_item_id_origin`) and has `it_priceofcost` 0. Its components follow until the next combo line. A line outside the
group between them does not end the combo (ct 588953). All 183 combo lines matched the association table, and so did
"PC ARMADA GAUSS" (ct 895016), which has no association rows but has `it_priceofcost` 0. No component line had
`it_priceofcost` 0.

A line here is any object with `ct_transaction`, `it_transaction`, `it_order`, `item_id`, `cantidad`, `it_price`,
`monto_unitario`, `monto_total` (its own qty x price), `en_grupo`, `it_priceofcost`, `es_item_combo` (the item has
combo components), `costo_unitario` and `costo_total` (its own cost, Costo D included, None when unknown).
"""

from __future__ import annotations

from types import SimpleNamespace

from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby
from typing import Any, Iterable, Optional

_CERO = Decimal(0)


@dataclass(frozen=True)
class FilaVenta:
    """One row: `linea` keys and describes it (for a combo, the combo's own line); `componentes` are the lines folded
    into it."""

    linea: Any
    componentes: tuple
    monto_total: Decimal
    monto_unitario: Optional[Decimal]
    costo_total: Optional[Decimal]
    costo_unitario: Optional[Decimal]
    es_combo: bool


def es_linea_de_combo(linea: Any) -> bool:
    """The combo's own line: a line of the association block that is a combo item, has GBP cost 0, or names no item."""
    if not linea.en_grupo:
        return False
    return bool(linea.es_item_combo) or linea.item_id is None or linea.it_priceofcost == 0


def _monto(linea: Any) -> Decimal:
    return _CERO if linea.monto_total is None else Decimal(linea.monto_total)


def _fila_simple(linea: Any) -> FilaVenta:
    return FilaVenta(
        linea=linea,
        componentes=(),
        monto_total=_monto(linea),
        monto_unitario=linea.monto_unitario,
        costo_total=linea.costo_total,
        costo_unitario=linea.costo_unitario,
        es_combo=False,
    )


def _fila_combo(cabecera: Any, componentes: list) -> FilaVenta:
    if not componentes:
        return FilaVenta(
            linea=cabecera,
            componentes=(),
            monto_total=_monto(cabecera),
            monto_unitario=cabecera.monto_unitario,
            costo_total=cabecera.costo_total,
            costo_unitario=cabecera.costo_unitario,
            es_combo=True,
        )
    cantidad = Decimal(cabecera.cantidad)
    monto = _monto(cabecera) + sum((_monto(c) for c in componentes), _CERO)
    costos = [c.costo_total for c in componentes]
    costo = None if any(c is None for c in costos) else sum((Decimal(c) for c in costos), _CERO)
    return FilaVenta(
        linea=cabecera,
        componentes=tuple(componentes),
        monto_total=monto,
        monto_unitario=monto / cantidad if cantidad else None,
        costo_total=costo,
        costo_unitario=None if costo is None or not cantidad else costo / cantidad,
        es_combo=True,
    )


def filas_de_documento(lineas: Iterable[Any]) -> list[FilaVenta]:
    """The rows of ONE document's lines, in `it_order` (then `it_transaction`); every line ends in exactly one row."""
    ordenadas = sorted(lineas, key=lambda ln: (ln.it_order is None, ln.it_order or 0, ln.it_transaction))
    bloques: list[tuple[Any, Optional[list]]] = []  # (line, its components when it is a combo line)
    componentes: Optional[list] = None  # those of the combo being read
    for linea in ordenadas:
        if es_linea_de_combo(linea):
            componentes = []
            bloques.append((linea, componentes))
        elif linea.en_grupo and componentes is not None:
            componentes.append(linea)
        else:
            bloques.append((linea, None))
    return [_fila_simple(ln) if comps is None else _fila_combo(ln, comps) for ln, comps in bloques]


def filas_de_lineas(lineas: Iterable[Any]) -> list[FilaVenta]:
    """The rows of the lines of any number of documents, document by document (first appearance order)."""
    por_documento: dict[int, list] = {}
    for linea in lineas:
        por_documento.setdefault(linea.ct_transaction, []).append(linea)
    return [fila for lineas_doc in por_documento.values() for fila in filas_de_documento(lineas_doc)]


def monto_por_documento(lineas: Iterable[Any]) -> dict[int, Decimal]:
    """Σ own qty x price of each document's lines: what its rows must add up to (post-write guard)."""
    total: dict[int, Decimal] = {}
    for ct, grupo in groupby(sorted(lineas, key=lambda ln: ln.ct_transaction), key=lambda ln: ln.ct_transaction):
        total[ct] = sum((_monto(ln) for ln in grupo), _CERO)
    return total


def fila_a_escribir(fila: FilaVenta) -> SimpleNamespace:
    """A metrics row to write (por fuera and Tienda Nube crons): the describing line's columns with the row's amounts,
    cost and combo marks. The line is a SQL row (`_mapping`)."""
    return SimpleNamespace(
        **{
            **fila.linea._mapping,
            "monto_total": fila.monto_total,
            "monto_unitario": fila.monto_unitario,
            "costo_total": fila.costo_total,
            "costo_unitario": fila.costo_unitario,
            "es_combo": fila.es_combo,
            "combo_group_id": fila.linea.it_transaction if fila.es_combo else None,
        }
    )
