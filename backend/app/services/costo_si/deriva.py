"""The cents drift of a recomputed costo SI is not a cost change (owner L0212-gbp-18).

The daily costo SI recompute rewrites a product's steps with a precision drift (prod 2026-12-02: 22.7531 -> 22.7527
USD at the same rate, handoffs/costo-ml-cambios-post-rollout.md). A stored sale is re-costed only by a real change of
the cost in force on its date, so every writer that re-costs a stored sale compares through this module: same currency,
same rate and a unit cost within `TOLERANCIA` (0.01 %) of the stored one is the same cost, and the stored one stays.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping, Optional

TOLERANCIA = Decimal("0.0001")

# The cost columns of a stored GBP sale (`ventas_fuera_ml_metricas`, `ventas_tienda_nube_metricas`).
CAMPOS_COSTO = ("costo_unitario", "costo_total", "moneda_costo", "cotizacion_dolar")

_CUATRO = Decimal("0.0001")


def _tc(valor: Optional[Decimal]) -> Optional[Decimal]:
    return None if valor is None else Decimal(valor).quantize(_CUATRO)


def misma_cifra(guardado: Optional[Decimal], nuevo: Optional[Decimal]) -> bool:
    """`nuevo` is `guardado` up to the drift tolerance; an unknown (None) or 0 cost is never the same as another."""
    if guardado is None or nuevo is None or guardado == 0:
        return False
    return abs(Decimal(nuevo) - Decimal(guardado)) <= abs(Decimal(guardado)) * TOLERANCIA


def mismo_costo(existente: Any, nuevo: Mapping[str, Any]) -> bool:
    """The stored row `existente` already holds the cost `nuevo` (the `CAMPOS_COSTO` a cron would write): same currency,
    same rate (4 decimals, as stored), and the same unit AND total cost up to the drift tolerance (a quantity change at
    the same unit cost is a new total, never drift)."""
    if existente is None:
        return False
    return (
        existente.moneda_costo == nuevo["moneda_costo"]
        and _tc(existente.cotizacion_dolar) == _tc(nuevo["cotizacion_dolar"])
        and misma_cifra(existente.costo_unitario, nuevo["costo_unitario"])
        and misma_cifra(existente.costo_total, nuevo["costo_total"])
    )


def sql_misma_cifra(guardado: str, nuevo: str) -> str:
    """`misma_cifra` as a SQL predicate over two numeric expressions."""
    return (
        f"({guardado} IS NOT NULL AND {nuevo} IS NOT NULL AND {guardado} <> 0"
        f" AND abs({nuevo} - {guardado}) <= abs({guardado}) * {TOLERANCIA})"
    )
