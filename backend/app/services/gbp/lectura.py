"""The check of a gbp-parser read whose emptiness decides a GBP write (review #2829 B1, R4-1).

gbp-parser answers HTTP 200 with `[{"error": ...}]` (a SOAP fault, an expired token) or `[{"raw": ...}]` (an answer it
cannot parse), and GBP itself with `[{"Column1": ...}]`. Read as "GBP has none", any of them would let the same record
be created twice, so a row without its id makes the whole read fail. `[]` is none.
"""

from __future__ import annotations

from typing import Any


class LecturaGbpInvalida(ValueError):
    """The read answered something that is not GBP's records: nothing is decided on it."""


def _es_error(fila: Any) -> bool:
    """The gbp-parser answers 200 with an `error` or `raw` row when the ERP fails."""
    return not isinstance(fila, dict) or "error" in fila or "raw" in fila


def erp_rows(answer: Any) -> list:
    """The rows of a sync's answer, as they came: `[]` and `[{"Column1": ...}]` are "no data"; an ERP failure raises."""
    if not isinstance(answer, list):
        raise ValueError(f"unexpected ERP answer: {str(answer)[:200]}")
    if len(answer) == 1 and _es_error(answer[0]):
        raise ValueError(f"the ERP answered with an error: {str(answer[0])[:200]}")
    return answer


def filas_con_id(filas: Any, campo: str) -> list[tuple[int, dict[str, Any]]]:
    """`(id, row)` of every row; raises `LecturaGbpInvalida` when any is not a GBP record with its `campo` id."""
    if not isinstance(filas, list):
        raise LecturaGbpInvalida("gbp-parser no devolvió una lista")
    leidas: list[tuple[int, dict[str, Any]]] = []
    for fila in filas:
        if _es_error(fila):
            raise LecturaGbpInvalida("gbp-parser no devolvió registros de GBP")
        try:
            leidas.append((int(fila.get(campo)), fila))
        except (TypeError, ValueError):
            raise LecturaGbpInvalida(f"un registro de GBP sin {campo}") from None
    return leidas
