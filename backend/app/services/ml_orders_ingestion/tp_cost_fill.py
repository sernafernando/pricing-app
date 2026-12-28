"""Fill sales flagged without a TP-Link cost when a list-8 price shows up
(metricas-ml-tplink-mode P2, the worker half; the script half is
`app/scripts/backfill_tp_cost.py`).

A sale whose `costo_tp_*` columns are NULL is flagged "Total TP incomplete".
When the ERP later loads a list-8 price for its item, these triggers queue the
item in `tp_cost_fill_queue` and `pg_notify` the worker:

- `tb_item_cost_list` (current list), coslis_id 8: on insert, and on an update
  that actually changes `coslis_price` or `curr_id` (a sync that rewrites the
  same values queues nothing);
- `tb_item_cost_list_history`, coslis_id 8: on insert. The resolver reads the
  HISTORY, and `sync_all_incremental` syncs the current list BEFORE the history:
  woken by the current list alone, the worker would run before the history row
  exists, dequeue the item and fill nothing. Also on an update that actually
  changes `iclh_price` or `curr_id`: `sync_item_cost_history` corrects existing
  history rows in place when the ERP fixes a past price.

The handler (`app/workers/handlers/tp_cost_fill.py`) drains the queue in
batches, one short transaction each: claim items, find the NULL rows of those
items and of the combos containing them, and resolve them with
`tp_cost_resolver` (prefetch once, then resolve per savepoint), shared with
the backfill script -- same rules (price at the sale date, else the
first price flagged approximate, combo precedence, rejected prices stay NULL),
same `costo_tp_unitario_ars IS NULL` guard on the UPDATE so a TP cost already
set is never rewritten -- except a first-price cost taken from a price that was
corrected within its first day (`corregir_primer_precio`). An item whose first
price is still settling stays queued, with `enqueued_at` set to the moment it
settles: the claim skips rows dated in the future, and a new list-8 change
dates the row now again. An item that still does not resolve (no usable price)
leaves the queue anyway: the next list-8 change queues it again. An item whose
fill FAILS (an error) is isolated in its own savepoint, charged an attempt with
`last_error`, and parked after `MAX_ATTEMPTS`; a new list-8 change resets it.

The metrics recompute is not done here: setting `costo_tp_unitario_ars` fires
the `ml_order_item_costos` UPDATE trigger (20261027_tp_metrics_columns), which
queues it at low priority.

`UPGRADE_SQL`/`DOWNGRADE_SQL` are the live definition; the migration
`20261029_tp_cost_fill_queue` carries a frozen copy.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set

from sqlalchemy import and_, or_, text
from sqlalchemy.orm import Session

from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrdersOps
from app.services.combos.componentes import CombosNoSincronizados, combos_que_contienen, exigir_combos_disponibles
from app.services.ml_orders_ingestion.tp_cost_resolver import (
    FUENTES_PRIMER_PRECIO,
    SKIP_ERROR,
    ZONA,
    BackfillTpResult,
    DatosLote,
    corregir_primer_precio,
    leer_datos,
    pendiente_tp,
    primeros_precios,
    resolver_y_escribir,
)

logger = logging.getLogger(__name__)

CHANNEL = "tp_cost_fill"
BATCH_ITEMS = 50
# Failed runs after which an item is PARKED: never claimed again until its
# list-8 price changes, which re-queues it with `attempts = 0`. Same shape as
# `order_metrics.queue`'s POISON_THRESHOLD.
MAX_ATTEMPTS = 5

UPGRADE_SQL: List[str] = [
    """
CREATE TABLE IF NOT EXISTS tp_cost_fill_queue (
    item_id INTEGER PRIMARY KEY,
    enqueued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
)
""",
    """
CREATE OR REPLACE FUNCTION tp_cost_fill_enqueue() RETURNS TRIGGER AS $trg$
BEGIN
    INSERT INTO tp_cost_fill_queue (item_id) VALUES (NEW.item_id)
    ON CONFLICT (item_id) DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL;
    PERFORM pg_notify('tp_cost_fill', '');
    RETURN NULL;
END;
$trg$ LANGUAGE plpgsql
""",
    """
CREATE TRIGGER trg_tp_cost_fill_list_insert
AFTER INSERT ON tb_item_cost_list
FOR EACH ROW WHEN (NEW.coslis_id = 8 AND NEW.item_id IS NOT NULL)
EXECUTE FUNCTION tp_cost_fill_enqueue()
""",
    """
CREATE TRIGGER trg_tp_cost_fill_list_update
AFTER UPDATE OF coslis_price, curr_id ON tb_item_cost_list
FOR EACH ROW WHEN (
    NEW.coslis_id = 8 AND NEW.item_id IS NOT NULL
    AND (OLD.coslis_price IS DISTINCT FROM NEW.coslis_price OR OLD.curr_id IS DISTINCT FROM NEW.curr_id)
)
EXECUTE FUNCTION tp_cost_fill_enqueue()
""",
    """
CREATE TRIGGER trg_tp_cost_fill_history_insert
AFTER INSERT ON tb_item_cost_list_history
FOR EACH ROW WHEN (NEW.coslis_id = 8 AND NEW.item_id IS NOT NULL)
EXECUTE FUNCTION tp_cost_fill_enqueue()
""",
    """
CREATE TRIGGER trg_tp_cost_fill_history_update
AFTER UPDATE OF iclh_price, curr_id ON tb_item_cost_list_history
FOR EACH ROW WHEN (
    NEW.coslis_id = 8 AND NEW.item_id IS NOT NULL
    AND (OLD.iclh_price IS DISTINCT FROM NEW.iclh_price OR OLD.curr_id IS DISTINCT FROM NEW.curr_id)
)
EXECUTE FUNCTION tp_cost_fill_enqueue()
""",
]

DOWNGRADE_SQL: List[str] = [
    "DROP TRIGGER IF EXISTS trg_tp_cost_fill_history_update ON tb_item_cost_list_history",
    "DROP TRIGGER IF EXISTS trg_tp_cost_fill_history_insert ON tb_item_cost_list_history",
    "DROP TRIGGER IF EXISTS trg_tp_cost_fill_list_update ON tb_item_cost_list",
    "DROP TRIGGER IF EXISTS trg_tp_cost_fill_list_insert ON tb_item_cost_list",
    "DROP FUNCTION IF EXISTS tp_cost_fill_enqueue()",
    "DROP TABLE IF EXISTS tp_cost_fill_queue",
]

# The ONE query an empty queue costs, on a table that is empty almost all the
# time. Parked items (`attempts >= MAX_ATTEMPTS`) are never claimed; items that
# already failed in THIS run are excluded so they cannot spin it. Fresh items
# (`attempts = 0`) go first; one waiting for its first price to settle is dated
# in the future. The rows stay in the queue, locked, until their
# own outcome is settled in the same transaction.
_CLAIM_SQL = text(
    """
SELECT item_id FROM tp_cost_fill_queue
WHERE attempts < :max_attempts AND enqueued_at <= clock_timestamp() AND NOT (item_id = ANY(CAST(:excluded AS integer[])))
ORDER BY attempts, item_id
LIMIT :limit
FOR UPDATE SKIP LOCKED
"""
)
_DONE_SQL = text("DELETE FROM tp_cost_fill_queue WHERE item_id = :item_id")
_WAIT_SQL = text(
    """
INSERT INTO tp_cost_fill_queue (item_id, enqueued_at) VALUES (:item_id, :hasta)
ON CONFLICT (item_id) DO UPDATE
SET enqueued_at = GREATEST(tp_cost_fill_queue.enqueued_at, EXCLUDED.enqueued_at), attempts = 0, last_error = NULL
"""
)
_FAILED_SQL = text(
    "UPDATE tp_cost_fill_queue SET attempts = attempts + 1, last_error = :error WHERE item_id = :item_id"
)


@dataclass
class FillBatch:
    items: int
    failed: List[int] = field(default_factory=list)
    combo_failed: List[int] = field(default_factory=list)
    result: BackfillTpResult = field(default_factory=BackfillTpResult)
    # Set when `combo_componentes` is empty: nothing was resolved or written
    # and the claimed items stay queued, uncharged (`items` is 0, so the
    # handler stops this run and the next wake or safety poll retries).
    combos_no_sincronizados: bool = False


def _combos_de(db: Session, items: Sequence[int]) -> Dict[int, Set[int]]:
    """`{component: {combos containing it}}` for the whole batch, one query.
    Raises `CombosNoSincronizados` while `combo_componentes` is empty: an empty
    reverse lookup would silently skip every combo of the batch."""
    exigir_combos_disponibles(db)
    return combos_que_contienen(db, items)


def _sumar(total: BackfillTpResult, parcial: BackfillTpResult) -> None:
    total.examined += parcial.examined
    total.resolved += parcial.resolved
    total.written += parcial.written
    total.skipped.update(parcial.skipped)
    total.resolved_by_fuente.update(parcial.resolved_by_fuente)
    total.written_by_fuente.update(parcial.written_by_fuente)


def _llenar(
    db: Session,
    filas: Sequence[Any],
    datos: DatosLote,
    total: BackfillTpResult,
    after: Optional[Callable[[Optional[datetime]], Any]] = None,
) -> None:
    """Resolves and writes `filas` over the prefetched `datos` inside their OWN
    savepoint, then runs `after` in it with the moment the first prices still
    settling will be usable (None: nothing to wait for). Any failure, including a row the
    resolver could not handle, rolls the savepoint back and re-raises; on
    success the counts join `total`. No reads happen here."""
    parcial = BackfillTpResult(examined=len(filas))
    savepoint = db.begin_nested()
    try:
        pendientes = [f for f in filas if f.costo_tp_fuente not in FUENTES_PRIMER_PRECIO]
        if pendientes:
            resolver_y_escribir(db, pendientes, datos, False, parcial)
        corregir_primer_precio(db, [f for f in filas if f.costo_tp_fuente in FUENTES_PRIMER_PRECIO], datos, parcial)
        if parcial.skipped[SKIP_ERROR]:
            raise RuntimeError(f"{parcial.skipped[SKIP_ERROR]} row(s) failed to resolve")
        if after is not None:
            after(parcial.asienta_at.replace(tzinfo=ZONA) if parcial.asienta_at else None)
        savepoint.commit()
    except Exception:
        savepoint.rollback()
        raise
    _sumar(total, parcial)


def _esperar(db: Session, item_ids: Iterable[int], hasta: datetime) -> None:
    for item_id in sorted(item_ids):
        db.execute(_WAIT_SQL, {"item_id": item_id, "hasta": hasta})


def _cerrar(db: Session, item_id: int, asienta_at: Optional[datetime], hasta: Optional[datetime]) -> None:
    """A processed item leaves the queue, or waits in it for a first price to
    settle: its own (`asienta_at`), whether or not a sale needs it by now, or
    one its sales need (`hasta`)."""
    if asienta_at is not None:
        hasta = max(asienta_at.replace(tzinfo=ZONA), hasta or asienta_at.replace(tzinfo=ZONA))
    if hasta is None:
        db.execute(_DONE_SQL, {"item_id": item_id})
    else:
        _esperar(db, [item_id], hasta)


def _esperar_combo(db: Session, componentes: Set[int], hasta: Optional[datetime]) -> None:
    """A combo has no queue row: its claimed components wait for it."""
    if hasta is not None:
        _esperar(db, componentes, hasta)


def _sin_combos(items: Sequence[int]) -> FillBatch:
    """The retryable skip for an empty `combo_componentes`: reported as an empty
    batch, the claimed items stay queued and uncharged."""
    logger.warning(
        "tp_cost.fill: combo_componentes is empty (combos not synced yet) -- "
        "%s claimed item(s) left queued, nothing written",
        len(items),
    )
    return FillBatch(items=0, combos_no_sincronizados=True)


def fill_batch(db: Session, limit: int, excluded: Iterable[int] = ()) -> FillBatch:
    """Claims up to `limit` queued items and fills the NULL TP cost of their
    sales and of the sales of combos containing them. Does not commit.

    READ first, in a fixed number of queries whatever the batch size: the
    claim, the combos containing the claimed items, the NULL cost rows of all
    of them, and the resolver's prefetch (`leer_datos`). Every savepoint below
    only resolves and writes.

    1. The CLAIMED items, each in its own savepoint over its own rows: a
       failure (an exception, or a row the resolver could not handle) rolls
       back that item's writes only and charges it an attempt with the error.
       A claimed item leaves the queue only when its own rows succeeded and
       neither it nor they wait for a first price to settle.
    2. Then the combos containing a claimed item that are NOT claimed
       themselves, each in its own savepoint: a broken combo never charges,
       undoes or parks a component. It is logged and reported in
       `combo_failed`, its sales stay NULL (flagged), and it is retried the
       next time one of its components is queued -- it has no queue row.

    A cost row belongs to exactly one product, so the two passes never touch
    the same row. An error outside any savepoint (claim, reads) propagates:
    the caller's transaction rolls back and the queue is unchanged.

    An empty `combo_componentes` (the combos sync has not filled it yet) is
    not an error but a retryable skip: the reads refuse before anything is
    written, the claimed items stay queued without an attempt charged, and
    the batch reports `items=0` with `combos_no_sincronizados`.
    """
    batch = FillBatch(items=0)
    items = [
        row[0]
        for row in db.execute(
            _CLAIM_SQL, {"max_attempts": MAX_ATTEMPTS, "excluded": sorted(set(excluded)), "limit": limit}
        )
    ]
    if not items:
        return batch
    try:
        combos = _combos_de(db, items)
    except CombosNoSincronizados:
        return _sin_combos(items)
    batch.items = len(items)

    reclamados = set(items)
    derivados: Dict[int, Set[int]] = {}  # combo -> claimed components that reach it
    for componente_id, contenedores in combos.items():
        for combo_id in contenedores - reclamados:
            derivados.setdefault(combo_id, set()).add(componente_id)

    corregidos, asentandose = primeros_precios(db, items)
    corregidos |= {combo_id for item_id in corregidos for combo_id in combos.get(item_id, ())}

    # By `producto_item_id` (indexed): rows with no TP cost yet, or with the
    # GBP list fallback ('lista_gbp') that a list-8 price now replaces; and the
    # first-price ones of a product whose first price was corrected.
    C = MlOrderItemCosto
    rows = (
        db.query(
            C.id,
            C.producto_item_id,
            MlOrdersOps.date_created,
            C.costo_tp_origen,
            C.costo_tp_moneda,
            C.costo_tp_tipo_cambio,
            C.costo_tp_unitario_ars,
            C.costo_tp_fuente,
        )
        .outerjoin(MlOrdersOps, MlOrdersOps.order_id == MlOrderItemCosto.order_id)
        .filter(
            or_(
                pendiente_tp(),
                and_(C.costo_tp_fuente.in_(FUENTES_PRIMER_PRECIO), C.producto_item_id.in_(sorted(corregidos))),
            ),
            MlOrderItemCosto.producto_item_id.in_(sorted(reclamados | set(derivados))),
        )
        .order_by(MlOrderItemCosto.id)
        .all()
    )
    try:
        datos = leer_datos(db, rows)
    except CombosNoSincronizados:
        # Wiped between the two reads: still nothing written, same skip.
        return _sin_combos(items)

    # Grouped once (rows arrive ordered by id, and keep that order per product).
    filas_por_producto: Dict[int, List[Any]] = {}
    for row in rows:
        filas_por_producto.setdefault(row.producto_item_id, []).append(row)

    for item_id in items:
        try:
            _llenar(
                db,
                filas_por_producto.get(item_id, []),
                datos,
                batch.result,
                after=partial(_cerrar, db, item_id, asentandose.get(item_id)),
            )
        except Exception as exc:  # noqa: BLE001 -- one item must never stop the batch
            logger.warning("tp_cost.fill: item_id=%s failed: %s", item_id, exc, exc_info=True)
            db.execute(_FAILED_SQL, {"item_id": item_id, "error": str(exc)[:500]})
            batch.failed.append(item_id)

    for combo_id in sorted(derivados):
        filas = filas_por_producto.get(combo_id, [])
        if not filas:
            continue
        try:
            esperan = derivados[combo_id] - set(batch.failed)
            _llenar(db, filas, datos, batch.result, after=partial(_esperar_combo, db, esperan))
        except Exception as exc:  # noqa: BLE001 -- a combo must never charge its components
            logger.warning(
                "tp_cost.fill: combo item_id=%s (via components %s) failed: %s",
                combo_id,
                sorted(derivados[combo_id]),
                exc,
                exc_info=True,
            )
            batch.combo_failed.append(combo_id)
    return batch
