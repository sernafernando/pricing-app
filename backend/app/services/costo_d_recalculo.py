"""What follows a change of the dated Costo D % (`pricing_constants.costo_d_porcentaje`, `app.services.costo_d`).

The screens that compute Costo D on read (the Métricas board, the PDF list) take the new % at once. What is stored
with the old factor over the dates whose factor moved is recomputed (`encolar`, in the constants' transaction):

- ventas por fuera lines (`sell_dirty`, canal `fuera`): the sell in / sell out allocation reads their Costo D, and the
  lines themselves do not change, so their triggers never fire (`sell.queue.enqueue_fuera_por_fecha`);
- `ventas_fuera_ml_metricas` and `ventas_tienda_nube_metricas` (stored cost, ganancia and markup): every product with a
  row in the range is queued in `costo_d_dirty` from the range's start; `sell.drain` re-costs those rows with the
  crons' own query (`costo_si_metricas_gbp`, `drenar`). Only that re-cost runs (no costo SI recompute, no other
  follow-up), exactly (`exacto`: the cents drift tolerance would swallow a 0.01 point step), and a cost typed by hand
  (`costo_manual`) is never overwritten. A re-costed Tienda Nube row queues its own `sell_dirty` through its trigger;
- the consumption of the offset groups with a % of cost offset (`offset_grupo_consumo`, `offset_grupo_resumen`): a
  por fuera or Tienda Nube sale's offset is a % of its Costo D. They are queued in `costo_d_grupos_dirty` and rebuilt
  by the same drain once the products are re-costed (`drenar_grupos`), with the post-deploy script's full rebuild
  (`recalcular_consumo_grupos.recalcular_grupo`: every channel, its filters and limits), never inside the admin's
  request. The individual offsets' consumption (`offset_individual_consumo`) only ever holds ML sales, which have no
  Costo D: nothing to rebuild there.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable, Dict, Optional

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.offset_ganancia import OFFSET_APLICA, OffsetGanancia
from app.models.offset_grupo import OffsetGrupo
from app.services import costo_si_metricas_gbp
from app.services.sell import queue as sell_queue

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

_RANGO = "DATE(fecha_venta) >= :desde AND (CAST(:hasta AS date) IS NULL OR DATE(fecha_venta) <= :hasta)"
_ENCOLAR_SQL = text(
    f"""
WITH productos AS (
    SELECT item_id FROM ventas_tienda_nube_metricas WHERE item_id IS NOT NULL AND {_RANGO}
    UNION
    SELECT item_id FROM ventas_fuera_ml_metricas WHERE item_id IS NOT NULL AND {_RANGO}
), encolados AS (
    INSERT INTO costo_d_dirty (item_id, desde)
    SELECT item_id, CAST(:desde AS date) FROM productos ORDER BY item_id
    ON CONFLICT (item_id) DO UPDATE
    SET desde = LEAST(costo_d_dirty.desde, EXCLUDED.desde), enqueued_at = now(), attempts = 0, last_error = NULL
    RETURNING 1
), n AS (
    SELECT count(*) AS n FROM encolados
)
SELECT n, (SELECT pg_notify('{sell_queue.CHANNEL}', '') WHERE n > 0) FROM n
"""
)


@dataclass(frozen=True)
class Encolado:
    lineas_fuera: int
    productos_metricas: int
    grupos_offsets: int = 0


def encolar(db: Session, desde: date, hasta: Optional[date]) -> Encolado:
    """Queue everything stored with the Costo D of `[desde, hasta]` (`hasta` None: open). Does not commit: the caller
    commits it with the constants change."""
    lineas = sell_queue.enqueue_fuera_por_fecha(db, desde, hasta)
    productos = int(db.execute(_ENCOLAR_SQL, {"desde": desde, "hasta": hasta}).scalar() or 0)
    return Encolado(lineas, productos, _encolar_grupos(db, desde, hasta))


def _encolar_grupos(db: Session, desde: date, hasta: Optional[date]) -> int:
    """The visible groups with an active % of cost offset on por fuera or Tienda Nube sales, in force at some day of
    the range."""
    filtros = [
        OffsetGrupo.oculto.is_(False),
        OffsetGanancia.tipo_offset == "porcentaje_costo",
        OFFSET_APLICA,
        or_(OffsetGanancia.aplica_fuera.is_(True), OffsetGanancia.aplica_tienda_nube.is_(True)),
        or_(OffsetGanancia.fecha_hasta.is_(None), OffsetGanancia.fecha_hasta >= desde),
    ]
    if hasta is not None:
        filtros.append(OffsetGanancia.fecha_desde <= hasta)
    grupos = [
        g
        for (g,) in db.query(OffsetGrupo.id)
        .join(OffsetGanancia, OffsetGanancia.grupo_id == OffsetGrupo.id)
        .filter(*filtros)
        .distinct()
        .order_by(OffsetGrupo.id)
        .all()
    ]
    if grupos:
        db.execute(
            text(
                "INSERT INTO costo_d_grupos_dirty (grupo_id) SELECT unnest(CAST(:g AS integer[])) "
                "ON CONFLICT (grupo_id) DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL"
            ),
            {"g": grupos},
        )
    return len(grupos)


def hay_pendientes(db: Session) -> bool:
    return bool(
        db.execute(
            text("SELECT EXISTS (SELECT 1 FROM costo_d_dirty WHERE attempts < :max)"), {"max": MAX_ATTEMPTS}
        ).scalar()
    )


@dataclass
class Drenado:
    productos: int = 0
    fallidos: Dict[int, str] = field(default_factory=dict)


def drenar(
    session_factory: Callable[[], object],
    deadline: datetime,
    *,
    is_transient: Callable[[BaseException], bool],
) -> Drenado:
    """Re-costs the queued products' stored metrics, one product per transaction, until the queue is empty or the
    deadline passes; same failure handling as `costo_si.queue.drenar` (charged, parked after `MAX_ATTEMPTS`; a
    transient error charges nothing and stops the run)."""
    out = Drenado()
    while datetime.now(timezone.utc) < deadline:
        item_id: Optional[int] = None
        try:
            with session_factory() as db:
                fila = db.execute(
                    text(
                        "SELECT item_id, desde FROM costo_d_dirty WHERE attempts < :max AND NOT (item_id = ANY(:ex))"
                        " ORDER BY enqueued_at, item_id LIMIT 1 FOR UPDATE SKIP LOCKED"
                    ),
                    {"max": MAX_ATTEMPTS, "ex": sorted(out.fallidos)},
                ).first()
                if fila is None:
                    break
                item_id, desde = int(fila[0]), fila[1]
                costo_si_metricas_gbp.recostear_fuera(db, item_id, desde, exacto=True)
                costo_si_metricas_gbp.recostear_tn(db, item_id, desde, exacto=True)
                db.execute(text("DELETE FROM costo_d_dirty WHERE item_id = :i"), {"i": item_id})
                db.commit()
            out.productos += 1
        except Exception as exc:
            if item_id is None:
                raise
            if is_transient(exc):
                logger.warning("costo_d: transient error on product %s, nothing charged; stopping: %s", item_id, exc)
                break
            logger.exception("costo_d: product %s not re-costed", item_id)
            out.fallidos[item_id] = f"{type(exc).__name__}: {exc}"
            with session_factory() as db:
                db.execute(
                    text("UPDATE costo_d_dirty SET attempts = attempts + 1, last_error = :e WHERE item_id = :i"),
                    {"i": item_id, "e": out.fallidos[item_id][:2000]},
                )
                db.commit()
    return out


def hay_grupos_pendientes(db: Session) -> bool:
    return bool(
        db.execute(
            text("SELECT EXISTS (SELECT 1 FROM costo_d_grupos_dirty WHERE attempts < :max)"), {"max": MAX_ATTEMPTS}
        ).scalar()
    )


def drenar_grupos(
    session_factory: Callable[[], object],
    deadline: datetime,
    *,
    is_transient: Callable[[BaseException], bool],
) -> Drenado:
    """Rebuilds the queued offset groups, one per transaction, with the post-deploy script's rebuild
    (`recalcular_consumo_grupos.recalcular_grupo`, which commits). Run once `costo_d_dirty` is empty, so their Tienda
    Nube sales already carry the new Costo D. Same failure handling as `drenar`; `productos` counts groups here."""
    from app.scripts import recalcular_consumo_grupos  # a script module: imported only when there is work

    out = Drenado()
    while datetime.now(timezone.utc) < deadline:
        grupo_id: Optional[int] = None
        try:
            with session_factory() as db:
                fila = db.execute(
                    text(
                        "SELECT grupo_id FROM costo_d_grupos_dirty WHERE attempts < :max AND NOT (grupo_id = ANY(:ex))"
                        " ORDER BY enqueued_at, grupo_id LIMIT 1 FOR UPDATE SKIP LOCKED"
                    ),
                    {"max": MAX_ATTEMPTS, "ex": sorted(out.fallidos)},
                ).first()
                if fila is None:
                    break
                grupo_id = int(fila[0])
                db.execute(text("DELETE FROM costo_d_grupos_dirty WHERE grupo_id = :g"), {"g": grupo_id})
                cotizacion = recalcular_consumo_grupos.obtener_cotizacion_actual(db)
                recalcular_consumo_grupos.recalcular_grupo(
                    db, grupo_id, cotizacion, verbose=False, estricto=True
                )  # commits
                db.commit()  # a no-op (group gone, no applicable offset) still drops its queue row
            out.productos += 1
        except Exception as exc:
            if grupo_id is None:
                raise
            if is_transient(exc):
                logger.warning("costo_d: transient error on group %s, nothing charged; stopping: %s", grupo_id, exc)
                break
            logger.exception("costo_d: group %s not rebuilt", grupo_id)
            out.fallidos[grupo_id] = f"{type(exc).__name__}: {exc}"
            with session_factory() as db:
                db.execute(
                    text(
                        "INSERT INTO costo_d_grupos_dirty (grupo_id, attempts, last_error) VALUES (:g, 1, :e) "
                        "ON CONFLICT (grupo_id) DO UPDATE SET attempts = costo_d_grupos_dirty.attempts + 1, "
                        "last_error = EXCLUDED.last_error"
                    ),
                    {"g": grupo_id, "e": out.fallidos[grupo_id][:2000]},
                )
                db.commit()
    return out
