"""One-shot, idempotent backfill of the stored % of Productos (owner: "tiene que ser inmediato se actualice un
producto"): products whose stored markups or Web Transferencia price no longer match the one shared recompute
(`web_transferencia.recalcular_tras_cambio_de_precio`), e.g. after a promo wrote a price without recomputing them.

It runs that same recompute one product per transaction and reports every value that changes (before → after).
Dry-run (the default) rolls each product back; `aplicar` commits it. A product whose recompute fails (a row held by a
user edit past `LOCK_TIMEOUT`, bad data) is rolled back alone, logged and reported as failed; the run goes on. A
second run finds nothing: only drifted values change, unchanged web prices are not rewritten. It writes no price but
the Web Transferencia one (none at all with `web=False`), and keeps a markup it cannot compute (unknown cost, no
commission), as the costo SI pass does.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.producto import ProductoPricing
from app.services.pricing_calculator import ContextoPricing
from app.services.recalcular_markups_service import MARKUPS_GUARDADOS
from app.services.web_transferencia import MOTIVO_SCRIPT, recalcular_tras_cambio_de_precio

logger = logging.getLogger(__name__)

COLUMNAS = tuple(markup for _, markup in MARKUPS_GUARDADOS) + ("precio_web_transferencia",)
PRECIOS = tuple(dict.fromkeys(precio for precio, _ in MARKUPS_GUARDADOS))
LOCK_TIMEOUT = "2s"  # a row a user is editing fails that product fast instead of blocking the app behind it
TOLERANCIA = 0.005  # stored values have 2 decimals: anything smaller is the same figure


@dataclass(frozen=True)
class Diferencia:
    item_id: int
    columna: str
    antes: Optional[float]
    despues: Optional[float]


@dataclass
class ResultadoBackfill:
    """What a run did, filled as it goes (so a caller still has it when the run is cut): `ok` recomputed without
    error, `cambiados` the ok ones with a value that differs, `fallidos` rolled back on an error."""

    ok: List[int] = field(default_factory=list)
    cambiados: List[int] = field(default_factory=list)
    fallidos: List[int] = field(default_factory=list)
    diferencias: List[Diferencia] = field(default_factory=list)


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
    db: Session,
    item_ids: Optional[Iterable[int]] = None,
    *,
    aplicar: bool = False,
    resultado: Optional[ResultadoBackfill] = None,
    web: bool = True,
) -> ResultadoBackfill:
    """Recompute the candidates' stored % and web price, one transaction per product: COMMITS it when `aplicar`,
    rolls it back otherwise. Fills and returns `resultado` (what differs, before → after, and which products are ok,
    changed or failed).

    `web=False` (`--sin-web`) never moves the Web Transferencia price; its markup (`markup_web_real`) is still
    recomputed, as a markup of the STORED web price over today's cost, like every other stored markup."""
    resultado = resultado if resultado is not None else ResultadoBackfill()
    contexto = ContextoPricing(db)  # constants, groups and commissions read once for the run
    postgres = db.get_bind().dialect.name == "postgresql"
    for item_id in candidatos(db, item_ids):
        try:
            if postgres:
                db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
            antes = _valores(db, [item_id]).get(item_id, ())
            recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_SCRIPT, web=web, limpiar=False, contexto=contexto)
            despues = _valores(db, [item_id]).get(item_id, ())
            if aplicar:
                db.commit()
            else:
                db.rollback()
        except Exception:  # noqa: BLE001 -- one product's failure is rolled back alone, logged and reported
            db.rollback()
            logger.exception("markups backfill: item %s failed and was rolled back; the run continues", item_id)
            resultado.fallidos.append(item_id)
            continue
        cambios = [Diferencia(item_id, c, a, d) for c, a, d in zip(COLUMNAS, antes, despues) if _distinto(a, d)]
        resultado.ok.append(item_id)
        if cambios:
            resultado.cambiados.append(item_id)
            resultado.diferencias.extend(cambios)
    return resultado
