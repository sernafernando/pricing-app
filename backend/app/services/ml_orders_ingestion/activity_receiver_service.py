"""Event-driven drain of the ml-webhook activity bridge
(ml-activity-receiver, slice 3 of 4).

The sweep (`sweep_service.run_sweep`) is a WINDOWED poll: it asks ML
`search_orders` for everything `date_last_updated` inside a rolling
window, on its own cadence. This module is the opposite shape: it asks
the bridge's `/api/ml/activity` feed for events SINCE an opaque cursor,
and is meant to be triggered by a lightweight ping (the router endpoint
in this same slice) rather than a fixed schedule. Slice 4 (deliberately
separate, not part of this slice) demotes the sweep's cadence to an
hourly audit once this path is observed draining successfully in
production -- until then the sweep's cadence is UNCHANGED and this path
is a pure addition, not a replacement.

Reuse, not reinvention (design D1-D5): this module calls the exact same
`process_batch` the sweep uses to upsert orders/shipments/payments, and
reuses the sweep's own run-lock/cursor helpers
(`try_acquire_run_lock`/`release_lock_as_idle`/`release_lock_as_error`/
`load_cursor`/`ensure_cursor_row`) under a DISTINCT `cursor_name`
(`ml_activity`), so this drain and the sweep can run concurrently without
ever racing the same row -- exactly the same reasoning that already lets
the sweep and `backfill_payments_costs_service` coexist.

What an activity event's id IS depends on its `resource`, not on the
`order_id` field (2026-09-30 incident): the bridge feed mixes topics, and
for `shipments` (`/shipments/<id>`) and `flex-handshakes`
(`/flex/sites/<site>/shipments/<id>/...`) events the `order_id` field
carries the SHIPMENT id. Asking ML `/orders/<shipment_id>` answers 404 and
left 393 permanent false `activity_unresolved` debts. Events are therefore
classified by `resource`: an order resource is fetched as before; a
shipment resource is translated to its order(s) through
`ml_orders_ops.shipping_id` (one bulk query per page, zero HTTP) and those
orders are refreshed; a shipment whose order we do not hold yet, and any
other resource, is ignored WITHOUT recording a debt (the order event will
arrive, and the sweep covers it anyway).

Why not `search_orders` (design D1, rejected alternative): an activity
event identifies an order (obs #2008) but carries no `date_last_updated`
window. Feeding those ids into `search_orders`'s window semantics would
recreate a second, ad hoc sweep keyed on whatever window happens to
contain "now" -- and could pull in orders no event ever mentioned,
defeating the point of an event-driven path. `get_order(order_id)` is the
one call shaped like the actual question: "what does ML say about THIS
order right now".

Per-order dedup is PER PASS, not per page (design D2): a single ML
"pack" can fan out into several events across one or more bridge pages,
each carrying the SAME `order_id` -- fetching the order again for every
one of those would multiply the HTTP cost by however many items happen
to share a pack, for zero additional information. `_seen_this_pass`
below is the pass-wide cache that makes a repeated `order_id` free
everywhere except the FIRST time it is seen in this drain invocation,
whether that first sighting was on this page or an earlier one.

Cursor-advance discipline (design D3/D4, the bookkeeping this slice
exists to prove):
  1. `activity_cursor` only ever advances to a page's `next_cursor`
     AFTER `process_batch` has opened, written, and COMMITTED its own
     short-lived session for every order this drain resolved from that
     page -- in a SEPARATE `get_background_db()` block, mirroring the
     sweep's own checkpoint-after-flush ordering.
  2. A page whose order resolution the per-pass budget or the deadline
     cut short is NOT advanced past -- the SAME `since` cursor is kept,
     so the identical page (same events, same order ids still owed a
     fetch) is re-asked next run instead of silently skipping whatever
     this pass could not reach. That pass is also not stamped complete
     (`release_lock_as_idle(complete=False)`), which is the sweep's own
     truncation contract, reused unchanged.
  3. HTTP 400 (`ActivityCursorRejected`) is deliberately left UNCAUGHT
     inside the loop: it propagates to `release_lock_as_error`, which
     marks the cursor row `state='error'` with the bridge's own message
     and leaves `activity_cursor` byte-identical -- an invalid cursor
     is a visible, operator-actionable failure, never a silent reset
     back to "never drained".

`orders_resolved` (a real `get_order` payload came back) is counted
SEPARATELY from `orders_not_attempted` (the per-pass budget or the
deadline was hit before this order's own fetch even started) and from
`orders_unresolved` (the fetch was attempted and ML returned nothing --
a genuine miss, e.g. a 404/timeout). Collapsing "never asked" into
"failed" was a real, already-shipped bug on this exact codepath
(commit `9cc60ef7`, `backfill_payments_costs_service.py`): a shipment
the budget never reached was charged a give-up attempt as if ML had
actually been asked and said no. This module keeps the same three-way
split from the start.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, literal, null, select

from app.core.config import settings
from app.core.database import get_background_db
from app.core.shutdown import ProcessStopping, is_stopping, raise_if_stopping
from app.models.ml_orders_ops import MlOpsDivergence, MlOrdersOps, MlOrdersOpsCuarentena, MlShipmentOps
from app.services.ml_orders_ingestion import shipment_refresh
from app.services.ml_orders_ingestion.ingestion_service import (
    TRANSIENT_TAG,
    QuarantineRetryResult,
    _insert_stmt,
    has_no_payload,
    past_backoff,
    retry_quarantined_orders,
)
from app.services.ml_orders_ingestion.sweep_service import (
    BATCH_SIZE,
    CURSOR_NAME as SWEEP_CURSOR_NAME,
    MAX_COST_FETCHES_PER_PASS,
    MAX_PAYMENT_FETCHES_PER_PASS,
    MAX_WINDOW_FETCHES_PER_PASS,
    STALE_LOCK_TIMEOUT,
    SweepResult,
    PASS_TIME_BUDGET,
    _pass_deadline_reached,
    ensure_cursor_row,
    load_cursor,
    process_batch,
    release_lock_as_error,
    release_lock_as_idle,
    try_acquire_run_lock,
)
from app.services.ml_webhook_client import ActivityCursorRejected, OrderFetch, ml_webhook_client
from app.utils.async_bridge import resolve_maybe_async

logger = logging.getLogger(__name__)

CURSOR_NAME = "ml_activity"

# Never reused by anything else: guards against a future refactor
# accidentally pointing this drain at the sweep's own cursor row (same
# discipline as `backfill_payments_costs_service.py`'s own guard). A
# plain `assert` is stripped under `python -O`; fail loudly and
# unconditionally instead.
if CURSOR_NAME == SWEEP_CURSOR_NAME:
    raise RuntimeError("activity_receiver_service.CURSOR_NAME must not collide with the sweep's own cursor name")

# A SEPARATE budget from the sweep's three (`MAX_WINDOW_FETCHES_PER_PASS`,
# `MAX_COST_FETCHES_PER_PASS`, `MAX_PAYMENT_FETCHES_PER_PASS`) -- reusing
# any one of them would reproduce the exact starvation those budgets were
# split apart to prevent: a burst of activity events resolving orders
# would compete for the same shared ceiling as page-walking or cost/
# payment sync on a concurrently-running sweep pass, and one path would
# starve the other for no reason. This budget covers ONLY the
# `get_order` fetches this drain performs to resolve an event's order id
# into a payload `process_batch` can upsert.
MAX_ACTIVITY_ORDER_FETCHES_PER_PASS = 500

# A page MUST be smaller than the per-pass order budget, and this is the
# whole reason the constant exists.
#
# The bridge clamps `limit` at 500. Asking for its maximum meant one page
# could hold as many unique orders as the pass is allowed to fetch, so a
# single page could exhaust the budget -- or hit the pass deadline --
# before every order on it was attempted. And an unfinished page does not
# advance the cursor, on purpose, so that nothing is skipped.
#
# Those two rules are each correct and together they wedge: the next pass
# re-asks the SAME page, runs short at the same place, and the cursor
# never moves. Observed in production on 2026-09-11 -- drains chaining
# back to back for over half an hour with the cursor frozen, while the
# orders recovery competed for the same proxy and made every fetch slow
# enough to hit the deadline mid-page.
#
# With a page comfortably smaller than the budget, a pass always finishes
# at least one page, so the cursor always moves. The safeguard stays
# intact for the case it was written for -- running out mid-page.
#
# HONEST LIMIT: this closes the BUDGET path, not the clock. A 100-order
# page still cannot finish if each fetch takes longer than the pass
# deadline divided by the page -- roughly 15s each today. No page size
# rules that out, so the stall is made LOUD rather than claimed
# impossible, and the alarm says which ceiling ran out: the budget is
# ours to raise, the clock means the fetches themselves got slow and
# raising anything would not help.
ACTIVITY_PAGE_LIMIT = 100

# Notified shipments read from ML at once; a deploy waits for one of these reads, not for the whole page.
SHIPMENTS_PER_READ = 8

if ACTIVITY_PAGE_LIMIT >= MAX_ACTIVITY_ORDER_FETCHES_PER_PASS:
    raise RuntimeError(
        "activity_receiver_service.ACTIVITY_PAGE_LIMIT must stay BELOW "
        "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS: a page the pass cannot finish freezes the cursor forever"
    )

FLAG_OFF_REASON = "ML_ORDERS_OPS_ENABLED is False"


@dataclass
class ActivityDrainResult:
    ran: bool
    pages_walked: int = 0
    # Pages whose cursor actually moved. A pass can walk pages and commit
    # NONE of them -- that is the shape of a stall, and it is invisible in
    # `pages_walked` alone.
    pages_advanced: int = 0
    # Which ceiling ended the unfinished page. See the alarm below.
    stalled_on_deadline: bool = False
    stalled_on_both: bool = False
    events_seen: int = 0
    events_without_order_id: int = 0
    orders_resolved: int = 0
    orders_unresolved: int = 0
    orders_not_attempted: int = 0
    # Everything below comes straight from `process_batch`'s own counters.
    # They are copied out on purpose: this result used to report only that
    # `get_order` had answered, and threw away what happened NEXT. When a
    # field-name mismatch made EVERY resolved order fail to map, the drain
    # still logged "drain complete ... resolved=N" and nothing anywhere
    # said that N orders had been discarded. A pass that ingests nothing
    # must not read like a pass that worked.
    orders_upserted: int = 0
    orders_skipped_stale: int = 0
    orders_mapping_error: int = 0
    orders_out_of_window: int = 0
    # 2026-09-14 incident: same shape as `SweepResult`'s own fields --
    # `orders_write_error` is THIS pass's fresh write failures,
    # `orders_quarantine_recovered`/`orders_quarantine_still_failed` come
    # from the automatic retry run once at the top of this pass.
    orders_write_error: int = 0
    # Shipments re-read straight from ML for their own shipment events (see `_held_shipments_to_refresh`).
    shipments_refreshed: int = 0
    orders_quarantine_recovered: int = 0
    orders_quarantine_still_failed: int = 0
    budget_exhausted: bool = False
    error: Optional[str] = None


_ORDER_RESOURCE = re.compile(r"^/orders/(\d+)$")
# `/shipments/<id>` and the flex form `/flex/sites/<site>/shipments/<id>/...`.
_SHIPMENT_RESOURCE = re.compile(r"^(?:/flex/sites/[A-Za-z]+)?/shipments/(\d+)(?:/.*)?$")


def _classify_event(event: Dict[str, Any]) -> tuple[Optional[str], Optional[int]]:
    """Returns ("order" | "shipment", id) from the event's `resource`, or
    (None, None) for anything else. The `order_id` field is NOT trusted:
    for non-order resources it carries another kind of id."""
    resource = event.get("resource")
    if not isinstance(resource, str):
        return None, None
    match = _ORDER_RESOURCE.match(resource)
    if match:
        return "order", int(match.group(1))
    match = _SHIPMENT_RESOURCE.match(resource)
    if match:
        return "shipment", int(match.group(1))
    return None, None


def _order_ids_for_shipments(db, shipment_ids: List[int]) -> List[int]:
    """Orders we hold whose `shipping_id` is one of `shipment_ids`: ONE
    bulk query for the whole page. A shipment with no order in our DB is
    simply absent from the result."""
    if not shipment_ids:
        return []
    rows = db.query(MlOrdersOps.order_id).filter(MlOrdersOps.shipping_id.in_(shipment_ids)).all()
    return [row[0] for row in rows]


def _held_shipments_to_refresh(events: List[Dict[str, Any]], refreshed_this_pass: set) -> List[int]:
    """The shipments of this page's shipment events that we hold, not re-read yet in this pass. Their event also
    re-reads the order, but ML moves a shipment without its order (a label printed from ML, a pack split that cancels
    it): re-reading only the order left `ml_shipments_ops` stale (17/12 incident). A shipment we do not hold is left to
    its order, as before."""
    ids: Dict[int, None] = {}
    for event in events:
        kind, resource_id = _classify_event(event)
        if kind == "shipment" and resource_id not in refreshed_this_pass:
            ids.setdefault(resource_id, None)
    if not ids:
        return []
    with get_background_db() as db:
        rows = db.query(MlShipmentOps.shipment_id).filter(MlShipmentOps.shipment_id.in_(list(ids))).all()
    held = {shipment_id for (shipment_id,) in rows}
    return [shipment_id for shipment_id in ids if shipment_id in held]


def _collect_new_order_ids(events: List[Dict[str, Any]], seen_this_pass: Dict[int, bool]) -> tuple[List[int], int]:
    """Returns (new_order_ids_in_page_order, events_without_order_id),
    where `new_order_ids` is insertion-ordered and excludes any id
    already resolved (successfully or not) earlier in THIS pass -- see
    module docstring on per-pass dedup.

    Order resources come first, in page order; orders translated from
    shipment resources follow. Both feed the same dedup, so a shipment and
    an order event for the SAME order fetch it once."""
    new_ids: Dict[int, None] = {}
    shipment_ids: Dict[int, None] = {}
    without_order_id = 0
    for event in events:
        if event.get("order_id") is None:
            without_order_id += 1
            continue
        kind, resource_id = _classify_event(event)
        if kind == "order":
            if resource_id not in seen_this_pass:
                new_ids.setdefault(resource_id, None)
        elif kind == "shipment":
            shipment_ids.setdefault(resource_id, None)
    if shipment_ids:
        with get_background_db() as db:
            translated = _order_ids_for_shipments(db, list(shipment_ids))
        for order_id in translated:
            if order_id not in seen_this_pass:
                new_ids.setdefault(order_id, None)
    return list(new_ids.keys()), without_order_id


# The error an unresolved order is quarantined with (no payload to replay).
UNRESOLVED_ERROR = TRANSIENT_TAG + "get_order returned nothing to the activity receiver"


def _record_unresolved_order(db, order_id: int) -> None:
    """A `get_order` that came back empty is a TRANSIENT answer -- the
    client's own docstring counts timeouts, network errors and 5xx as
    `None` -- so it must not vanish once the cursor moves past its page.

    Why the debt is recorded instead of holding the cursor: refusing to
    advance while ANY order is unresolved wedges the whole feed behind a
    single permanently-dead order, which is precisely the bug fixed in
    `9cc60ef7` for the payments/costs backfill (a row that never settled
    blocked every candidate behind it). Recording the debt keeps the
    stream moving AND keeps the miss recorded.

    The debt is a quarantine row with no `raw_order` (remove-ml-divergences
    D2b; it used to be an `ml_ops_divergence` row): the replay skips it, since
    there is nothing to replay, and it is settled once the order lands in
    `ml_orders_ops` (`_clear_unresolved_orders` below for this drain's own
    orders, `_clear_resolved_unresolved_debts` for every other writer).
    Inserted only if the order has no row yet: a quarantined write error keeps
    its payload, and a repeated miss changes nothing. The first miss of an
    order is logged with its id.
    """
    stmt = (
        _insert_stmt(db, MlOrdersOpsCuarentena.__table__)
        .values(order_id=order_id, raw_order=null(), error=UNRESOLVED_ERROR, intentos=1)
        .on_conflict_do_nothing(index_elements=["order_id"])
    )
    if db.execute(stmt).rowcount:
        logger.warning(
            "activity_receiver: order_id=%s unresolved (get_order returned nothing); "
            "quarantined without payload until the order lands",
            order_id,
        )


def _unresolved_debts(db):
    """The quarantine rows with no payload (`has_no_payload`). A row WITH one is a write that failed: only the
    replay settles it, so none of the clears below may touch it."""
    return db.query(MlOrdersOpsCuarentena).filter(has_no_payload())


def _clear_unresolved_orders(db, order_ids) -> None:
    """A later pass DID resolve these orders, so the recorded debt is
    settled and must not linger as a permanent false alarm -- the same
    lesson as clearing the cost-sync give-up counter on success."""
    if not order_ids:
        return
    _unresolved_debts(db).filter(MlOrdersOpsCuarentena.order_id.in_(list(order_ids))).delete(synchronize_session=False)


def _clear_resolved_unresolved_debts(db) -> int:
    """Settles any unresolved-order debt whose order has since landed in
    `ml_orders_ops` -- by definition a false alarm, since the debt means
    "we could not fetch this order" and the order is right there.

    Why this exists alongside `_clear_unresolved_orders` above: that
    function only clears ids THIS drain pass just resolved, on the
    receiver's own page loop. An order picked up later by the sweep's own
    upsert (its ordinary window pass, or the audit/backfill re-ingesting it)
    would otherwise leave its debt open forever -- 358 of these had
    accumulated in production, 29 naming an order already present in
    `ml_orders_ops`.

    Safe by construction: the filter only ever selects `order_id`s that
    appear in `ml_orders_ops`, so a real, still-open miss cannot be
    touched, and only rows with no payload, so a quarantined write error is
    left to the replay. One statement covers the sweep, the backfill, the
    receiver and the already-open backlog. Idempotent.

    Returns the number of debt rows cleared, purely for logging/tests.
    """
    resolved_order_ids = db.query(MlOrdersOps.order_id)
    return (
        _unresolved_debts(db)
        .filter(MlOrdersOpsCuarentena.order_id.in_(resolved_order_ids))
        .delete(synchronize_session=False)
    )


def _adopt_legacy_unresolved_debts(db) -> int:
    """Moves into the quarantine every open debt still in the legacy `ml_ops_divergence` table (rows
    `kind='unknown'`, `field='activity_unresolved'`, state open or acknowledged), and deletes it there.

    D2b's migration moved the open debts it found. Until the receiver restarts on the new code, the old one keeps
    recording debts in the legacy table after that copy ran, and nothing else would ever read them; so every open
    debt left there is one of those, and the sweep pass adopts it. A quarantined payload wins, and that order's legacy
    debt stays (a downgrade keeps it). Only debts the quarantine holds without payload are deleted: under READ
    COMMITTED a debt committed between the copy and the delete is not in the copy's snapshot, and waits for the next
    pass instead of vanishing. Idempotent. Remove with the table (remove-ml-divergences D3). Returns the legacy rows
    moved.
    """
    open_debt = (
        MlOpsDivergence.kind == "unknown",
        MlOpsDivergence.field == "activity_unresolved",
        MlOpsDivergence.state.in_(("open", "acknowledged")),
    )
    legacy = select(
        MlOpsDivergence.order_id, null(), literal(UNRESOLVED_ERROR), literal(1), MlOpsDivergence.detected_at
    ).where(*open_debt)
    db.execute(
        _insert_stmt(db, MlOrdersOpsCuarentena.__table__)
        .from_select(["order_id", "raw_order", "error", "intentos", "primera_falla_at"], legacy)
        .on_conflict_do_nothing(index_elements=["order_id"])
    )
    copied = select(MlOrdersOpsCuarentena.order_id).where(has_no_payload())
    moved = (
        db.query(MlOpsDivergence)
        .filter(*open_debt, MlOpsDivergence.order_id.in_(copied))
        .delete(synchronize_session=False)
    )
    if moved:
        logger.warning("activity_receiver: moved %s legacy unresolved-order debt(s) into the quarantine", moved)
    return moved


def _clear_shipment_id_unresolved_debts(db) -> int:
    """Settles the false debts recorded before events were classified by
    `resource`: a debt whose id is the `shipping_id` of an order we hold
    names a SHIPMENT, not a missing sale (393 of them in production on
    2026-09-30).

    Safe by construction, same shape as `_clear_resolved_unresolved_debts`:
    the filter only ever selects ids that appear in
    `ml_orders_ops.shipping_id` (NULLs excluded), so a debt whose id is not
    a shipping_id we hold -- a real, still-open miss -- cannot be touched,
    and only rows with no payload. Idempotent. Returns the rows cleared.
    """
    known_shipping_ids = db.query(MlOrdersOps.shipping_id).filter(MlOrdersOps.shipping_id.isnot(None))
    return (
        _unresolved_debts(db)
        .filter(MlOrdersOpsCuarentena.order_id.in_(known_shipping_ids))
        .delete(synchronize_session=False)
    )


# Orders asked again of ML per `refetch_unresolved_orders` pass. Each is one
# proxy call of up to 10s, made before the write session opens, so the pass is
# also bounded by the caller's deadline.
MAX_REFETCHES_PER_PASS = 20


@dataclass
class RefetchResult:
    """Outcome of one `refetch_unresolved_orders` pass. `attempted` counts the
    rows an answer was applied to (not one that took a payload meanwhile).
    `dropped`: ML has no such order. `failed`: a fetch that failed, or an
    order that came back but did not land (it keeps its row)."""

    attempted: int = 0
    landed: int = 0
    dropped: int = 0
    failed: int = 0


def _fetch_order(order_id: int) -> OrderFetch:
    try:
        return resolve_maybe_async(ml_webhook_client.fetch_order(order_id))
    except Exception:
        logger.warning("activity_receiver: re-fetch of order_id=%s raised; counted as failed", order_id, exc_info=True)
        return OrderFetch("error")


def refetch_unresolved_orders(
    limit: int = MAX_REFETCHES_PER_PASS, deadline: Optional[datetime] = None
) -> RefetchResult:
    """Asks ML again for the orders the activity receiver never got (the
    quarantine rows with no payload, remove-ml-divergences D2c), so a miss no
    longer waits for the sweep to come across its order.

    Every row with no payload is asked once past the replay's backoff
    (`past_backoff`), selected by `has_no_payload` alone and never capped: a
    row the replay of a worker still on the old code re-quarantined during the
    deploy carries a `[permanent]` tag but is still a miss. HTTP never runs
    inside a session (DB pool rule), and no new fetch starts once `deadline`
    has passed. Then, per order:
      - ML gives it back: it goes through `process_batch`, exactly as the
        receiver handles an order it did get (window floor, shipment, cost and
        payment fetches). Its row is deleted only if the order then is in
        `ml_orders_ops`; any other outcome keeps it for the next backoff;
      - ML says it does not exist (`not_found`): the row is deleted, with one
        log line;
      - anything else: the attempt is counted, the row goes back to
        `UNRESOLVED_ERROR` and waits for its next backoff.
    A row that took a payload in the meantime (another writer quarantined the
    order's write error) is left to the replay.
    """
    result = RefetchResult()
    if not settings.ML_ORDERS_OPS_ENABLED:
        return result
    now = datetime.now(timezone.utc)
    with get_background_db() as db:
        due = [
            order_id
            for (order_id,) in db.query(MlOrdersOpsCuarentena.order_id)
            .filter(has_no_payload(), past_backoff(now))
            .order_by(MlOrdersOpsCuarentena.ultimo_intento_at.asc())
            .limit(limit)
        ]
    answers: Dict[int, OrderFetch] = {}
    for order_id in due:
        if deadline is not None and datetime.now(timezone.utc) >= deadline:
            break
        answers[order_id] = _fetch_order(order_id)
    if not answers:
        return result

    returned: Dict[int, Dict[str, Any]] = {}
    with get_background_db() as db:
        for order_id, answer in answers.items():
            row = _unresolved_debts(db).filter(MlOrdersOpsCuarentena.order_id == order_id)
            if row.with_for_update(skip_locked=True).first() is None:
                continue
            result.attempted += 1
            if answer.status == "ok":
                returned[order_id] = answer.payload
                # Counted before the write: if `process_batch` raises, the row still waits for its backoff.
                row.update(
                    {"intentos": MlOrdersOpsCuarentena.intentos + 1, "ultimo_intento_at": func.now()},
                    synchronize_session=False,
                )
            elif answer.status == "not_found":
                row.delete(synchronize_session=False)
                logger.warning("activity_receiver: ML has no order_id=%s; dropped from the quarantine", order_id)
                result.dropped += 1
            else:
                row.update(
                    {
                        "intentos": MlOrdersOpsCuarentena.intentos + 1,
                        "ultimo_intento_at": func.now(),
                        "error": UNRESOLVED_ERROR,
                    },
                    synchronize_session=False,
                )
                result.failed += 1
    if not returned:
        return result

    # Identical to `drain_activity`'s floor and per-pass budgets.
    process_batch(
        list(returned.values()),
        now - timedelta(days=settings.ML_ORDERS_OPS_WINDOW_DAYS),
        SweepResult(ran=True),
        [MAX_WINDOW_FETCHES_PER_PASS],
        [MAX_COST_FETCHES_PER_PASS],
        now,
        [MAX_PAYMENT_FETCHES_PER_PASS],
    )
    # Fail-safe: a row without payload is deleted only once its order is known to be final, i.e. found in
    # `ml_orders_ops`. `process_batch` reports no per-order outcome, so an order it left out -- outside the window, a
    # mapping error, a per-pass budget that ran out, a write that failed together with its quarantine -- keeps its
    # row, attempt already counted, and is asked again after the backoff. A write that failed and was quarantined now
    # carries its payload and is the replay's.
    ids = list(returned)
    with get_background_db() as db:
        landed_ids = [oid for (oid,) in db.query(MlOrdersOps.order_id).filter(MlOrdersOps.order_id.in_(ids))]
        if landed_ids:
            _unresolved_debts(db).filter(MlOrdersOpsCuarentena.order_id.in_(landed_ids)).delete(
                synchronize_session=False
            )
    result.landed += len(landed_ids)
    result.failed += len(ids) - len(landed_ids)
    return result


def drain_activity() -> ActivityDrainResult:
    """Entry point for the ping endpoint's background task (this same
    slice). Flag-gated exactly like the sweep/backfill: a complete no-op
    (zero HTTP calls, zero DB writes/reads beyond the flag check) while
    `ML_ORDERS_OPS_ENABLED` is False, and `error` stays `None` in that
    case -- the flag being off is an expected outcome, not a failure."""
    if not settings.ML_ORDERS_OPS_ENABLED:
        logger.info("activity_receiver: did not run (%s)", FLAG_OFF_REASON)
        return ActivityDrainResult(ran=False)

    now = datetime.now(timezone.utc)
    # Identical to `run_sweep`'s own floor (`sweep_service.py:1135`):
    # passing `now()` here would make `process_batch` log every real order
    # as out-of-window and ingest none.
    window_from_floor = now - timedelta(days=settings.ML_ORDERS_OPS_WINDOW_DAYS)

    with get_background_db() as db:
        acquired = try_acquire_run_lock(db, now, cursor_name=CURSOR_NAME, stale_timeout=STALE_LOCK_TIMEOUT)
        if not acquired:
            logger.info("activity_receiver: another drain is already in flight, skipping this ping")
            return ActivityDrainResult(ran=False, error="already running")
        ensure_cursor_row(db, cursor_name=CURSOR_NAME)
        cursor = load_cursor(db, cursor_name=CURSOR_NAME)
        since = cursor.activity_cursor if cursor is not None else None

    result = ActivityDrainResult(ran=True)
    pass_started_at = now
    complete = True
    failure: Optional[BaseException] = None

    # Own budgets, kept separate from the sweep's own running pass for
    # the reasons documented on each constant above/in `sweep_service`.
    order_fetch_budget = [MAX_ACTIVITY_ORDER_FETCHES_PER_PASS]
    shipment_budget = [MAX_WINDOW_FETCHES_PER_PASS]
    cost_budget = [MAX_COST_FETCHES_PER_PASS]
    payment_budget = [MAX_PAYMENT_FETCHES_PER_PASS]

    # `process_batch` folds its counters into whatever `SweepResult` it is
    # given; this drain does not report those counters itself (the ping
    # endpoint reports THIS module's own event/order counters), but
    # `process_batch` requires one to accumulate into across every chunk
    # of this pass.
    batch_result = SweepResult(ran=True)
    seen_this_pass: Dict[int, bool] = {}
    refreshed_this_pass: set = set()

    try:
        # Automatic quarantine retry (2026-09-14 incident): re-attempt every
        # write-failed order from its stored raw payload before touching
        # anything new. Zero HTTP calls -- the payload is already in hand.
        #
        # INSIDE this `try`, and in its OWN session, on purpose. The lock is
        # taken in the block above, whose COMMIT lands outside every
        # try/finally; while that block only held the lock and one SELECT
        # its commit was trivial, but carrying up to fifty upserts, deletes
        # and quarantine inserts through it means a failed commit escapes
        # and strands the lock for thirty minutes -- the exact failure that
        # cost four days of ingestion. The module docstring says closing
        # each individual path failed three times and the release is
        # guaranteed by STRUCTURE; this belongs inside that structure.
        try:
            with get_background_db() as retry_db:
                quarantine_result = retry_quarantined_orders(retry_db)
        except Exception:  # noqa: BLE001
            logger.exception("activity_receiver: quarantine retry failed; continuing with the pass")
            quarantine_result = QuarantineRetryResult()
        result.orders_quarantine_recovered = quarantine_result.recovered
        result.orders_quarantine_still_failed = quarantine_result.still_failed
        if quarantine_result.attempted:
            logger.warning(
                "activity_receiver: quarantine retry — attempted=%s recovered=%s still_failed=%s",
                quarantine_result.attempted,
                quarantine_result.recovered,
                quarantine_result.still_failed,
            )

        while True:
            raise_if_stopping()
            if _pass_deadline_reached(pass_started_at):
                logger.warning("activity_receiver: pass deadline reached before the next page fetch; stopping")
                complete = False
                # A CLEAN stop, not a stall: the pass ended between pages
                # with whatever it had already committed.
                result.budget_exhausted = True
                break

            page = resolve_maybe_async(ml_webhook_client.get_activity(since=since, limit=ACTIVITY_PAGE_LIMIT))
            if page is None:
                # Retryable (timeout/network/5xx) -- NOT a persistent
                # error like an invalid cursor. Stop this pass without
                # advancing; the same `since` is retried next run.
                logger.warning("activity_receiver: get_activity returned no page (retryable); stopping this pass")
                complete = False
                break

            events = page.get("events") or []
            has_more = bool(page.get("has_more"))
            next_cursor = page.get("next_cursor")

            result.pages_walked += 1
            result.events_seen += len(events)

            new_order_ids, without_order_id = _collect_new_order_ids(events, seen_this_pass)
            result.events_without_order_id += without_order_id

            stopped_by_deadline = False
            stopped_by_budget = False
            resolved_raw_orders: List[Dict[str, Any]] = []
            page_seen: Dict[int, bool] = {}
            page_not_attempted = 0
            for order_id in new_order_ids:
                raise_if_stopping()
                out_of_budget = order_fetch_budget[0] <= 0
                out_of_time = _pass_deadline_reached(pass_started_at)
                if out_of_budget or out_of_time:
                    page_not_attempted += 1
                    # WHICH ceiling ran out decides what an operator does
                    # about it: the budget is ours to raise, the clock
                    # means the fetches themselves got slow (contention,
                    # a degraded proxy) and raising anything would not
                    # help. Collapsing them sends whoever reads the alarm
                    # to the wrong lever.
                    if out_of_time:
                        stopped_by_deadline = True
                    else:
                        stopped_by_budget = True
                    continue
                order_fetch_budget[0] -= 1
                try:
                    raw_order = resolve_maybe_async(ml_webhook_client.get_order(order_id))
                except Exception:
                    logger.warning(
                        "activity_receiver: order_id=%s fetch raised unexpectedly; treated as unresolved",
                        order_id,
                        exc_info=True,
                    )
                    raw_order = None

                if isinstance(raw_order, dict):
                    seen_this_pass[order_id] = True
                    page_seen[order_id] = True
                    resolved_raw_orders.append(raw_order)
                    result.orders_resolved += 1
                else:
                    seen_this_pass[order_id] = False
                    page_seen[order_id] = False
                    result.orders_unresolved += 1

            if page_not_attempted:
                result.orders_not_attempted += page_not_attempted

            # The debt of this page's misses is persisted BEFORE the
            # cursor can move past them, and the debt of orders that
            # resolved this time is cleared in the same session.
            page_resolved_ids = [oid for oid, ok in page_seen.items() if ok]
            page_unresolved_ids = [oid for oid, ok in page_seen.items() if not ok]
            if page_resolved_ids or page_unresolved_ids:
                with get_background_db() as db:
                    _clear_unresolved_orders(db, page_resolved_ids)
                    for order_id in page_unresolved_ids:
                        _record_unresolved_order(db, order_id)

            # HTTP-before-write: every `get_order` call for this page is
            # already done above. `process_batch` itself does its own
            # HTTP (shipment/payment fetch) before ITS write session
            # opens -- unchanged, reused as-is.
            for start in range(0, len(resolved_raw_orders), BATCH_SIZE):
                chunk = resolved_raw_orders[start : start + BATCH_SIZE]
                process_batch(
                    chunk,
                    window_from_floor,
                    batch_result,
                    shipment_budget,
                    cost_budget,
                    pass_started_at,
                    payment_budget,
                    stoppable=True,
                )

            # Fold `process_batch`'s own accounting into ours. Without
            # this the drain reports "resolved" and stops there, which is
            # only the HTTP half of the story -- an order can be resolved
            # and then dropped on the floor for a mapping error, and a
            # result that cannot say so is a result that lies.
            result.orders_upserted = batch_result.orders_upserted
            result.orders_skipped_stale = batch_result.orders_skipped_stale
            result.orders_mapping_error = batch_result.orders_mapping_error
            result.orders_out_of_window = batch_result.orders_out_of_window
            result.orders_write_error = batch_result.orders_write_error

            # The shipment events re-read the shipment itself too, once per pass. Best effort: any failure is logged
            # and the shipment is re-read by `ml_shipments.refresh_open`, so it never holds the cursor back.
            # First, every notified shipment we hold is marked as notified now, in its own committed write: until a
            # later read stores it, a label print asks ML live instead of trusting our row. A failure here is not
            # swallowed: the page is not advanced, so no notification is lost.
            notified = _held_shipments_to_refresh(events, set())
            if notified:
                with get_background_db() as db:
                    shipment_refresh.mark_notified(db, notified)
                    db.commit()
            try:
                page_shipments = [sid for sid in notified if sid not in refreshed_this_pass]
                for start in range(0, len(page_shipments), SHIPMENTS_PER_READ):
                    if is_stopping() or _pass_deadline_reached(pass_started_at):
                        break
                    group = page_shipments[start : start + SHIPMENTS_PER_READ]
                    refreshed_this_pass.update(group)
                    restante = (pass_started_at + PASS_TIME_BUDGET - datetime.now(timezone.utc)).total_seconds()
                    lectura = shipment_refresh.refresh_shipments(group, restante)
                    result.shipments_refreshed += len(lectura.payloads)
                    if lectura.rate_limited:  # the periodic pass reads the rest
                        break
            except Exception:
                logger.warning(
                    "activity_receiver: direct shipment re-read failed; left to the periodic pass", exc_info=True
                )

            raise_if_stopping()

            if page_not_attempted:
                # The budget (or the deadline) was spent before every new
                # order id on THIS page got a fetch -- this page is not
                # fully handled. Do NOT advance past it: `since` stays
                # put, so the identical page (same events, same
                # still-owed order ids) is re-asked next run instead of
                # silently skipping whatever this pass could not reach.
                complete = False
                result.budget_exhausted = True
                # Both ceilings can run out on the SAME page: some orders
                # skipped for want of budget, the rest for want of time.
                # Reporting only the clock would tell an operator that
                # raising the budget cannot help, when for part of the page
                # it would. Only a page stopped PURELY by the clock earns
                # that claim.
                result.stalled_on_deadline = stopped_by_deadline and not stopped_by_budget
                result.stalled_on_both = stopped_by_deadline and stopped_by_budget
                break

            if not isinstance(next_cursor, str) or not next_cursor:
                # The bridge did not hand back a usable cursor. Writing
                # this into `activity_cursor` would persist NULL -- the
                # exact "silent reset back to never-drained" the module
                # docstring promises is impossible, and the next run
                # would re-drain the whole feed from zero. With
                # `has_more` still true it is also an infinite loop:
                # `since` returns to the start, `seen_this_pass`
                # suppresses every `get_order`, and the walk spins
                # against the bridge until the pass deadline. Treat it
                # like an unusable page: keep `since` intact, do not
                # stamp the pass complete, and stop.
                logger.error(
                    "activity_receiver: bridge returned no usable next_cursor (%r) with has_more=%r; "
                    "keeping activity_cursor=%r and stopping this pass",
                    next_cursor,
                    has_more,
                    since,
                )
                complete = False
                result.error = "bridge returned no usable next_cursor"
                break

            # Every order id this page introduced is resolved (or
            # genuinely answered "no" by ML) and its batch(es) committed
            # above -- ONLY NOW is it safe to move the cursor past it.
            with get_background_db() as db:
                # `ensure_cursor_row` already guaranteed this row exists
                # before the loop started.
                write_cursor = load_cursor(db, cursor_name=CURSOR_NAME)
                write_cursor.activity_cursor = next_cursor
            result.pages_advanced += 1
            since = next_cursor

            if not has_more:
                break
    except ProcessStopping:
        # A deploy. The page in progress is not advanced past, so the next drain asks for it again.
        logger.info("activity_receiver: the process is stopping; the next drain resumes from the same cursor")
        complete = False
    except ActivityCursorRejected as e:
        # Deliberately NOT caught earlier: the bridge rejected the
        # cursor outright, which must be visible and operator-
        # actionable, never silently reset to zero (module docstring).
        logger.error("activity_receiver: bridge rejected activity_cursor=%r: %s", since, e)
        failure = e
        result.error = str(e)
    except Exception as e:  # noqa: BLE001
        logger.exception("activity_receiver: drain failed unexpectedly, releasing the run lock")
        failure = e
        result.error = f"{type(e).__name__}: {e}"
    finally:
        if failure is not None:
            release_lock_as_error(failure, cursor_name=CURSOR_NAME)
        else:
            release_lock_as_idle(now, complete=complete, cursor_name=CURSOR_NAME)

    # Walking pages and committing none of them means the cursor did not
    # move: the next pass re-asks the same page and runs short in the same
    # place. That is a stall, not slowness, and it has to say so -- a pass
    # that reports "stopped early" forever reads like a busy system.
    if result.pages_walked and not result.pages_advanced and result.error is None and not is_stopping():
        logger.error(
            "activity_receiver: walked %d page(s) and advanced the cursor past NONE of them — the drain is "
            "stalled, not merely busy (events=%s resolved=%s not_attempted=%s). Ran out of: %s. A page that "
            "cannot be finished within one pass freezes the feed.",
            result.pages_walked,
            result.events_seen,
            result.orders_resolved,
            result.orders_not_attempted,
            "the pass clock AND the order-fetch budget (raising the budget helps only part of it)"
            if result.stalled_on_both
            else (
                "the pass clock (fetches are slow — contention or a degraded proxy; raising the budget will not help)"
                if result.stalled_on_deadline
                else "the order-fetch budget (ours to raise)"
            ),
        )

    if result.budget_exhausted:
        logger.warning(
            "activity_receiver: pass stopped early (order fetch budget %d or deadline); next run resumes "
            "from the same cursor",
            MAX_ACTIVITY_ORDER_FETCHES_PER_PASS,
        )

    return result
