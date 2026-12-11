"""`sell.drain` (sell-in-sell-out T5): drains `sell_dirty` and recomputes the
sell-in allocation of every product the queued sale lines touch. No cron.

Each batch is ONE short `get_background_db()` transaction:

1. claim up to `BATCH_SIZE` lines (`FOR UPDATE SKIP LOCKED`, so concurrent
   drains split the queue instead of waiting on each other);
2. collect their products: the queued product plus the products the line's
   stored consumptions are filed under (a fuera / TN line moved to another
   product is queued under the NEW one only; its OLD product is found here);
3. nothing per product any more: the FIFO lot allocation and the % of cost
   bonuses (`bonos_costo`, T25b) are retired (sell-in-costo-si T5 PR A: costo
   SI replaced the lots, S14, and holds the loyalty, L24); their stored rows
   stay as they were;
4. ack the lines whose products all succeeded; charge the rest
   (`attempts`/`last_error`). A charged line is not claimed again in this run,
   and is parked after `queue.MAX_ATTEMPTS` until a new change re-queues it.

An error outside the per-product savepoint (step 2, a recompute that does not
isolate it, step 4) rolls the whole batch back, so no line would ever be
charged and the next wake would claim the same batch again: one bad line would
stall the queue. Instead the drain retries that batch one line per transaction
(re-claimed with `SKIP LOCKED`), charging, in its own transaction, only the
line that still fails, and only while it is still the version that failed (a
re-queue that landed meanwhile is a fresh change). The others drain; the bad
one is parked in time.

Only a line's own fault is charged. A transient infrastructure error
(`is_transient`: a lost connection, a deadlock, a serialization failure, a
lock_not_available) charges nothing: the run stops, the lines stay queued as
they were, and the next wake retries them. A statement timeout (57014) is NOT
transient: a product whose recompute always times out would otherwise stop the
drain on every wake forever, so it is charged and parks like any bad line.

Step 3 also queues, set-based, the sell-out campaigns the lines can move
(`app.services.sell_out.queue.enqueue_ventas`), in a savepoint that never
blocks sell in (`_fan_out_sell_out`); `sell_out.drain` rebuilds them.
After the sale lines, the same run drains the costo SI queue (`costo_si_dirty`, sell-in-costo-si T2: a sell in, a
bonus or a purchase link changed), one product per transaction (`costo_si.queue.drenar`); its triggers notify this
same channel. A costo SI failure is charged to its product and never to the sale lines. Then the ML sales those costo SI
changes re-cost (`ml_costo_si_dirty`, T3 PR 7), in bounded passes (`_drain_ml_costo_si`); and the stored metrics a dated Costo D
% change re-costs (`costo_d_dirty`, `_drain_costo_d`), before the ML pass. It never calls Mercado Libre
(this is the sales worker): costo SI's Full comes from the ML stock and sales the app already stores (`full_ml`).
Wired like `tp_cost.fill`:
`channels=("sell_dirty",)` with no `interval`/`run_at_local`, so
`WorkerRuntime.drain_once` runs it on every LISTEN wake and on every safety
poll. On an empty queue that costs one query.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session

from app.core.database import get_background_db
from app.services.combos.componentes import CombosNoSincronizados
from app.services import costo_d_recalculo
from app.services.costo_si import queue as costo_si_queue
from app.services.ml_orders_ingestion import recongelar_costo_si
from app.services.sell import queue
from app.services.sell_in.costing import RecomputeResult
from app.services.sell_out import queue as sell_out_queue
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

Claimed = Tuple[str, int, Optional[int]]

# How long the sell-out fan-out waits for a campaign's queue row held by a running `sell_out.drain` batch.
SELL_OUT_LOCK_TIMEOUT = sell_out_queue.LOCK_TIMEOUT

# deadlock, serialization failure, lock_not_available; plus class 08 (connection exceptions).
# Not 57014 (query_canceled / statement_timeout): it can be a product's own, permanent fault.
_TRANSIENT_SQLSTATES = frozenset({"40P01", "40001", "55P03"})


def is_transient(exc: BaseException) -> bool:
    """True for an infrastructure error that says nothing about the line being
    processed, so retrying later can succeed: an invalidated connection, a
    connection-level `OperationalError` without SQLSTATE, a class 08 SQLSTATE,
    or one of `_TRANSIENT_SQLSTATES`. Also an unsynced combo bill of materials
    (`CombosNoSincronizados`): the lines are fine, and they drain once the
    combos sync fills the table, instead of being charged and parked."""
    if isinstance(exc, CombosNoSincronizados):
        return True
    if not isinstance(exc, DBAPIError):
        return False
    if exc.connection_invalidated:
        return True
    pgcode = getattr(exc.orig, "pgcode", None)
    if pgcode is None:
        return isinstance(exc, OperationalError)
    return pgcode in _TRANSIENT_SQLSTATES or pgcode.startswith("08")


class SellDrainHandler:
    """`JobHandler` for `sell.drain`."""

    name = "sell.drain"
    channels: Tuple[str, ...] = (queue.CHANNEL,)
    interval: Optional[timedelta] = None
    run_at_local: Optional[time] = None

    def run(self, ctx: WorkerContext) -> JobResult:
        detail = {"lines": 0, "batches": 0, "products": 0, "inserted": 0, "deleted": 0, "failed": 0}
        failed_lines: Set[queue.Line] = set()
        stopped = False
        while not stopped and datetime.now(timezone.utc) < ctx.deadline:
            claimed: List[Claimed] = []
            try:
                with get_background_db() as db:
                    if db.get_bind().dialect.name != "postgresql":
                        # The queue, its triggers and SKIP LOCKED are Postgres-only.
                        break
                    claimed = queue.claim_batch(db, queue.BATCH_SIZE, excluded=failed_lines)
                    if not claimed:
                        break
                    result, failed, parked = _recompute_and_settle(db, claimed)
                _log_parked(parked, failed)  # only once the charges are committed
            except Exception as exc:
                if is_transient(exc):
                    logger.warning("sell.drain: transient error, nothing charged; the next wake retries: %s", exc)
                    break
                if not claimed:
                    raise  # nothing was claimed: not a line's fault
                logger.exception("sell.drain: batch of %s line(s) failed; retrying it line by line", len(claimed))
                result, failed, stopped, processed = _line_by_line(claimed, ctx.deadline)
            else:
                processed = len(claimed)
            failed_lines.update(failed)
            detail["lines"] += processed
            detail["batches"] += 1
            detail["products"] += result.products
            detail["inserted"] += result.inserted
            detail["deleted"] += result.deleted
            detail["failed"] += len(failed)
            if result.bonos_costo_fallidos:  # only when some: the detail is otherwise as before T25b
                detail["bonos_costo_fallidos"] = detail.get("bonos_costo_fallidos", 0) + result.bonos_costo_fallidos
            if failed:
                logger.warning("sell.drain: %s line(s) failed: %s", len(failed), failed)
            if len(claimed) < queue.BATCH_SIZE:
                break
        if detail["failed"]:
            logger.warning("sell.drain: run charged %s failed line(s)", detail["failed"])
        if not stopped:
            detail.update(_drain_costo_si(ctx))
            detail.update(_drain_costo_d(ctx))
            detail.update(_drain_ml_costo_si(ctx))
        return JobResult(success=True, detail=detail)


def _drain_costo_si(ctx: WorkerContext) -> dict:
    """The costo SI queue (module docstring), after the sale lines committed: it never fails the job. Only when
    something is queued: an empty queue costs one query."""
    try:
        return _drenar_costo_si(ctx)
    except Exception as exc:  # the queue keeps the products; the next wake retries them
        if is_transient(exc):
            logger.warning("sell.drain: costo SI pass stopped by a transient error: %s", exc)
        else:
            logger.exception("sell.drain: costo SI pass failed")
        return {"costo_si_error": f"{type(exc).__name__}: {exc}"}


def _drenar_costo_si(ctx: WorkerContext) -> dict:
    with get_background_db() as db:
        if db.get_bind().dialect.name != "postgresql" or not costo_si_queue.hay_pendientes(db):
            return {}
    drenado = costo_si_queue.drenar(get_background_db, ctx.deadline, is_transient=is_transient)
    return {
        "costo_si": drenado.productos,
        "costo_si_cambiados": drenado.cambiados,
        "costo_si_fallidos": len(drenado.fallidos),
    }


def _drain_costo_d(ctx: WorkerContext) -> dict:
    """The stored metrics a dated Costo D % change re-costs (`costo_d_dirty`, `costo_d_recalculo.drenar`). It never
    fails the job, same as `_drain_costo_si`; an empty queue costs one query."""
    try:
        with get_background_db() as db:
            if db.get_bind().dialect.name != "postgresql":
                return {}
            productos, grupos = costo_d_recalculo.hay_pendientes(db), costo_d_recalculo.hay_grupos_pendientes(db)
        out: dict = {}
        if productos:
            drenado = costo_d_recalculo.drenar(get_background_db, ctx.deadline, is_transient=is_transient)
            out = {"costo_d": drenado.productos, "costo_d_fallidos": len(drenado.fallidos)}
            with get_background_db() as db:
                productos = costo_d_recalculo.hay_pendientes(db)
        # the offset groups after their products: their Tienda Nube sales must carry the new cost first
        if grupos and not productos:
            grupos_drenados = costo_d_recalculo.drenar_grupos(
                get_background_db, ctx.deadline, is_transient=is_transient
            )
            out.update(
                {"costo_d_grupos": grupos_drenados.productos, "costo_d_grupos_fallidos": len(grupos_drenados.fallidos)}
            )
    except Exception as exc:  # the queues keep their rows; the next wake retries them
        if is_transient(exc):
            logger.warning("sell.drain: Costo D re-cost stopped by a transient error: %s", exc)
        else:
            logger.exception("sell.drain: Costo D re-cost failed")
        return {"costo_d_error": f"{type(exc).__name__}: {exc}"}
    return out


def _drain_ml_costo_si(ctx: WorkerContext) -> dict:
    """The ML sales a costo SI change re-costs (`ml_costo_si_dirty`, sell-in-costo-si T3 PR 7, L15), after the costo
    SI pass that queued them: at most `recongelar_costo_si.LIMITE_POR_PASADA` products per run, the rest stays queued
    for the next wake. It never fails the job, same as `_drain_costo_si`."""
    try:
        with get_background_db() as db:
            if db.get_bind().dialect.name != "postgresql" or not recongelar_costo_si.hay_pendientes(db):
                return {}
        drenado = recongelar_costo_si.drenar(get_background_db, ctx.deadline, is_transient=is_transient)
    except Exception as exc:  # the queue keeps the products; the next wake retries them
        if is_transient(exc):
            logger.warning("sell.drain: ML costo SI re-freeze stopped by a transient error: %s", exc)
        else:
            logger.exception("sell.drain: ML costo SI re-freeze failed")
        return {"ml_costo_si_error": f"{type(exc).__name__}: {exc}"}
    return {
        "ml_costo_si": drenado.productos,
        "ml_costo_si_filas": drenado.filas,
        "ml_costo_si_fallidos": len(drenado.fallidos),
    }


def _recompute_and_settle(
    db: Session, claimed: Sequence[Claimed]
) -> Tuple[RecomputeResult, Dict[queue.Line, str], List[queue.Line]]:
    """Recomputes every product the claimed lines touch, acks the lines whose
    products all succeeded and charges the rest; the third value lists the
    charged lines that park. Does not commit, so it does not log the parks:
    the caller does, once its transaction committed."""
    products = queue.products_of(db, claimed)
    items = set().union(*products.values())
    # T5 PR A (sell-in-costo-si): no FIFO allocation and no per-sale cost bonus any more. Costo SI replaced the lots
    # (S14) and holds the loyalty through its invoices (L24: "no podemos descontarselo dos veces"), so nothing is
    # inserted or deleted and no product fails here.
    result = RecomputeResult(products=len(items))
    _fan_out_sell_out(db, list(products))
    failed: Dict[queue.Line, str] = {
        line: "; ".join(f"item {item}: {result.failed[item]}" for item in sorted(suyos & result.failed.keys()))
        for line, suyos in products.items()
        if suyos & result.failed.keys()
    }
    parked = queue.settle(db, [line for line in products if line not in failed], failed)
    return result, failed, parked


def _fan_out_sell_out(db: Session, lines: List[queue.Line]) -> None:
    """Sell out (T7 S3): queues the campaigns these lines can move, in a savepoint so it never blocks
    sell in. Waiting longer than `SELL_OUT_LOCK_TIMEOUT` for a queue row (a long `sell_out.drain` batch
    holds it) raises 55P03, transient: the whole batch rolls back uncharged and the next wake retries,
    so the signal is not lost. Any other error is rolled back to the savepoint and logged; the sell-in
    batch commits (`sell_out_queue.lock_timeout`)."""
    try:
        with sell_out_queue.lock_timeout(db, SELL_OUT_LOCK_TIMEOUT):
            sell_out_queue.enqueue_ventas(db, lines)
    except Exception as exc:
        if is_transient(exc):
            raise
        logger.exception("sell.drain: sell-out fan-out failed; sell in goes on, the campaigns are not queued")


def _log_parked(parked: Sequence[queue.Line], errors: Dict[queue.Line, str]) -> None:
    """An ERROR per committed park, so it reaches alerting: a parked line is no
    longer retried until its sale changes, and many at once mean a systemic bug."""
    for canal, ref in parked:
        logger.error(
            "sell.drain: line %s/%s parked after %s attempts; retried only when its sale changes again: %s",
            canal,
            ref,
            queue.MAX_ATTEMPTS,
            errors[(canal, ref)],
        )


def _line_by_line(
    claimed: Sequence[Claimed], deadline: datetime
) -> Tuple[RecomputeResult, Dict[queue.Line, str], bool, int]:
    """Retries a batch that failed as a whole, one line per transaction. A line
    that fails on its own is charged in a separate transaction (its own rolled
    back), only if it is still the version claimed. A line another drain took,
    or that was acked or parked meanwhile, is skipped. Lines left when the
    deadline passes, or after a transient error (even one raised while
    charging; third value True: stop the run), stay queued, untouched, for the
    next wake. The fourth value counts the lines actually processed."""
    total = RecomputeResult()
    processed = 0
    failed: Dict[queue.Line, str] = {}
    for canal, ref, _ in claimed:
        if datetime.now(timezone.utc) >= deadline:
            break
        line = (canal, ref)
        version: Optional[datetime] = None
        try:
            with get_background_db() as db:
                again = queue.claim_line(db, line)
                if again is None:
                    continue
                row, version = again
                result, line_failed, parked = _recompute_and_settle(db, [row])
            _log_parked(parked, line_failed)  # committed
        except Exception as exc:
            if is_transient(exc):
                logger.warning("sell.drain: transient error on line %s, nothing charged; stopping: %s", line, exc)
                return total, failed, True, processed
            if version is None:
                raise  # failed before the line was claimed: not the line's fault
            logger.exception("sell.drain: line %s failed", line)
            line_failed = {line: f"{type(exc).__name__}: {exc}"}
            try:
                with get_background_db() as db:
                    attempts = queue.charge(db, line, line_failed[line], version)
                if attempts is None:
                    logger.info("sell.drain: line %s was re-queued meanwhile; not charged", line)
                elif attempts >= queue.MAX_ATTEMPTS:
                    _log_parked([line], line_failed)  # committed: logged after the charge's block
            except Exception as charge_exc:
                if not is_transient(charge_exc):
                    raise
                logger.warning(
                    "sell.drain: transient error charging line %s, not charged; stopping: %s", line, charge_exc
                )
                return total, failed, True, processed
            result = RecomputeResult()
        processed += 1
        failed.update(line_failed)
        total.products += result.products
        total.inserted += result.inserted
        total.deleted += result.deleted
        total.bonos_costo_fallidos += result.bonos_costo_fallidos
    return total, failed, False, processed


drain = SellDrainHandler()
