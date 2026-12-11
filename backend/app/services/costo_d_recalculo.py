"""What follows a change of the dated Costo D % (`pricing_constants.costo_d_porcentaje`, `app.services.costo_d`).

The screens that compute Costo D on read (the Métricas board, the PDF list) take the new % at once. What is stored
with the old factor is queued for recomputation over the dates whose factor changed, through the existing queues:

- ventas por fuera lines (`sell_dirty`, canal `fuera`): the sell in / sell out allocation reads their Costo D, and the
  lines themselves do not change, so their triggers never fire (`sell.queue.enqueue_fuera_por_fecha`);
- `ventas_fuera_ml_metricas` and `ventas_tienda_nube_metricas` (stored cost, ganancia and markup): every product with a
  row in the range is queued in `costo_si_dirty` with its follow-ups from the range's start
  (`costo_si.queue.encolar_seguimientos`); the drain re-costs those rows with the crons' own query
  (`costo_si_metricas_gbp`), and a re-costed Tienda Nube row queues its own `sell_dirty` through its trigger.

Not queued: the offsets consumption tables (`offset_grupo_consumo`, `offset_individual_consumo`) have no queue; they
are rebuilt by `scripts/recalcular_consumo_grupos.py` / `recalcular_consumo_offsets.py` (or the group's recalcular endpoint).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.costo_si import queue as costo_si_queue
from app.services.sell import queue as sell_queue

_PRODUCTOS_SQL = text(
    """
SELECT item_id FROM ventas_tienda_nube_metricas
WHERE item_id IS NOT NULL AND DATE(fecha_venta) >= :desde AND (CAST(:hasta AS date) IS NULL OR DATE(fecha_venta) <= :hasta)
UNION
SELECT item_id FROM ventas_fuera_ml_metricas
WHERE item_id IS NOT NULL AND DATE(fecha_venta) >= :desde AND (CAST(:hasta AS date) IS NULL OR DATE(fecha_venta) <= :hasta)
"""
)


@dataclass(frozen=True)
class Encolado:
    lineas_fuera: int
    productos_metricas: int


def encolar(db: Session, desde: date, hasta: Optional[date]) -> Encolado:
    """Queue the recomputation of everything stored with Costo D dated in `[desde, hasta]` (`hasta` None: open).
    Does not commit: the caller commits it with the constants change."""
    lineas = sell_queue.enqueue_fuera_por_fecha(db, desde, hasta)
    productos = [int(r[0]) for r in db.execute(_PRODUCTOS_SQL, {"desde": desde, "hasta": hasta})]
    return Encolado(lineas, costo_si_queue.encolar_seguimientos(db, productos, desde))
