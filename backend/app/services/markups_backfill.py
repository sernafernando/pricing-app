"""One-shot, idempotent backfill of the stored % of Productos (owner: "tiene que ser inmediato se actualice un
producto"): products whose stored markups or Web Transferencia price no longer match the one shared recompute
(`web_transferencia.recalcular_tras_cambio_de_precio`), e.g. after a promo wrote a price without recomputing them.

It runs that same recompute in chunks and reports every value that changes (before → after). Dry-run (the default)
rolls each chunk back; `aplicar` commits it. A second run finds nothing: only drifted values change, unchanged web
prices are not rewritten. It writes no price but the Web Transferencia one, and keeps a markup it cannot compute
(unknown cost, no commission), as the costo SI pass does.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.producto import ProductoPricing
from app.services.recalcular_markups_service import MARKUPS_GUARDADOS
from app.services.web_transferencia import MOTIVO_SCRIPT, recalcular_tras_cambio_de_precio

COLUMNAS = tuple(markup for _, markup in MARKUPS_GUARDADOS) + ("precio_web_transferencia",)
PRECIOS = tuple(dict.fromkeys(precio for precio, _ in MARKUPS_GUARDADOS))
TAMANO_LOTE = 200
TOLERANCIA = 0.005  # stored values have 2 decimals: anything smaller is the same figure


@dataclass(frozen=True)
class Diferencia:
    item_id: int
    columna: str
    antes: Optional[float]
    despues: Optional[float]


def _valores(db: Session, ids: List[int]) -> Dict[int, Tuple[Optional[float], ...]]:
    filas = db.query(ProductoPricing.item_id, *[getattr(ProductoPricing, c) for c in COLUMNAS]).filter(
        ProductoPricing.item_id.in_(ids)
    )
    return {fila[0]: tuple(None if v is None else float(v) for v in fila[1:]) for fila in filas}


def _distinto(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is not b
    return abs(a - b) > TOLERANCIA


def candidatos(db: Session, item_ids: Optional[Iterable[int]] = None) -> List[int]:
    """Every product with at least one stored price (the only ones with a markup to recompute), in item order."""
    query = db.query(ProductoPricing.item_id).filter(or_(*[getattr(ProductoPricing, p).isnot(None) for p in PRECIOS]))
    if item_ids is not None:
        query = query.filter(ProductoPricing.item_id.in_(sorted({int(i) for i in item_ids})))
    return [item_id for (item_id,) in query.order_by(ProductoPricing.item_id)]


def backfill(
    db: Session, item_ids: Optional[Iterable[int]] = None, *, aplicar: bool = False, tamano_lote: int = TAMANO_LOTE
) -> List[Diferencia]:
    """Recompute the candidates' stored % and web price; returns what differs (before → after). COMMITS each chunk
    when `aplicar`, rolls it back otherwise."""
    diferencias: List[Diferencia] = []
    ids = candidatos(db, item_ids)
    for inicio in range(0, len(ids), tamano_lote):
        parte = ids[inicio : inicio + tamano_lote]
        if db.get_bind().dialect.name == "postgresql":
            # A row held by a user edit fails this chunk instead of stalling it (rerun: it is idempotent).
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
        antes = _valores(db, parte)
        recalcular_tras_cambio_de_precio(db, parte, MOTIVO_SCRIPT, limpiar=False)
        despues = _valores(db, parte)
        for item_id in parte:
            for columna, a, d in zip(COLUMNAS, antes.get(item_id, ()), despues.get(item_id, ())):
                if _distinto(a, d):
                    diferencias.append(Diferencia(item_id, columna, a, d))
        if aplicar:
            db.commit()
        else:
            db.rollback()
    return diferencias
