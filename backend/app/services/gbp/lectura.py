"""The check of a gbp-parser read whose emptiness decides a GBP write (review #2829 B1, R4-1).

gbp-parser answers HTTP 200 with `[{"error": ...}]` (a SOAP fault, an expired token) or `[{"raw": ...}]` (an answer it
cannot parse), and GBP itself with `[{"Column1": ...}]`. Read as "GBP has none", any of them would let the same record
be created twice, so a row without its id makes the whole read fail. `[]` is none.
"""

from __future__ import annotations

from typing import Any


class LecturaGbpInvalida(ValueError):
    """The read answered something that is not GBP's records: nothing is decided on it."""


def filas_con_id(filas: Any, campo: str) -> list[tuple[int, dict[str, Any]]]:
    """`(id, row)` of every row; raises `LecturaGbpInvalida` when any is not a GBP record with its `campo` id."""
    if not isinstance(filas, list):
        raise LecturaGbpInvalida("gbp-parser no devolvió una lista")
    leidas: list[tuple[int, dict[str, Any]]] = []
    for fila in filas:
        if not isinstance(fila, dict) or "error" in fila or "raw" in fila:
            raise LecturaGbpInvalida("gbp-parser no devolvió registros de GBP")
        try:
            leidas.append((int(fila.get(campo)), fila))
        except (TypeError, ValueError):
            raise LecturaGbpInvalida(f"un registro de GBP sin {campo}") from None
    return leidas
