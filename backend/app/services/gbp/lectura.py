"""The check of a gbp-parser read whose emptiness decides a GBP write (review #2829 B1, R4-1).

gbp-parser answers HTTP 200 with `[{"error": ...}]` (a SOAP fault, an expired token) or `[{"raw": ...}]` (an answer it
cannot parse), and GBP itself with `[{"Column1": ...}]`. Read as "GBP has none", any of them would let the same record
be created twice, so a row without its id makes the whole read fail. `[]` is none.
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class LecturaGbpInvalida(ValueError):
    """The read answered something that is not GBP's records: nothing is decided on it."""


def _es_error(fila: Any) -> bool:
    """The gbp-parser answers 200 with an `error` or `raw` row when the ERP fails."""
    return not isinstance(fila, dict) or "error" in fila or "raw" in fila


DIAS_SIEMPRE_CON_DATOS = 30  # in a window this long GBP always has orders and documents; a shorter one can be quiet


def erp_rows(answer: Any, *, always_has_data: bool = False) -> list:
    """The rows of a sync's answer; an ERP failure raises, so the run fails and is retried.

    GBP says "nothing in that range" with `[{"Column1": "-9"}]`: it is `[]`, and a quiet period is a good run. Any other
    negative code (-3, an unknown script) is a failure. With `always_has_data` (stock, a whole table, a long window) an
    empty answer is a failure too: it can only be a read that went wrong."""
    if not isinstance(answer, list):
        raise ValueError(f"unexpected ERP answer: {str(answer)[:200]}")
    rows = answer
    if len(answer) == 1:
        if _es_error(answer[0]):
            raise ValueError(f"the ERP answered with an error: {str(answer[0])[:200]}")
        if "Column1" in answer[0]:
            value = answer[0]["Column1"]
            code = str(value).strip()
            if code != "-9":
                caller = sys._getframe(1).f_code
                # A short code or a blank is shown; of anything else only its length, it could be someone's data.
                shown = repr(value) if re.fullmatch(r"None|[-\d.]{0,6}", code) else f"a text of {len(code)} characters"
                logger.warning(
                    "GBP answered Column1 = %s, not -9 (%s, %s)", shown, Path(caller.co_filename).name, caller.co_name
                )
            if code.startswith("-") and code != "-9":
                raise ValueError(f"the ERP answered with error code {code[:20]}")
            rows = []
    if always_has_data and not rows:
        raise ValueError("the ERP answered without rows, and there always are")
    return rows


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
