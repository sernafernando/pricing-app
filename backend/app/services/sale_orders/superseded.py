"""Superseded sale order lines: GBP re-saves an edited order with new line ids, our mirror keeps the old ones.

When an order is edited and saved, GBP inserts a new set of lines (new `sod_id`) and moves the old set to its history
table. Our mirror upserts by `(comp_id, bra_id, soh_id, sod_id)`, so it kept both sets and the Preparación screen
summed them ("10 routers y salía 20"). This module flags the old lines with `sod_superseded_at`; it never deletes a
row (owner: "gbp borra datos viejos ... si empezamos a borrar cosas que no devuelve vamos a vaciar por error nuestras
copias").

The rule, scoped to ONE order that GBP returned in this run:

- a local line L is a candidate when it is not flagged yet and its `sod_id` is not in GBP's answer for that order;
- an incremental answer may hold only part of an order's lines, so candidates are confirmed against ONE per-order
  read (the full current line set). Every unflagged local line missing from that full, non-empty read is flagged:
  an older generation of a re-saved line, a line whose priority was renumbered, or a line removed on edit (owner:
  "a nivel visual no tienen que mostrarse las dos"). If the read fails or holds no line of the order, nothing is
  marked;
- a line GBP returns again is un-flagged (the upsert writes `sod_superseded_at = NULL`).

An order GBP did not return is never touched: not returned can mean "purged by GBP for space".

The same functions serve the 5-minute sync (`app.scripts.sync_sale_orders_all`) and the one-off backfill
(`app.scripts.backfill_sale_order_superseded`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Awaitable, Callable, Iterable, Mapping, Optional, Sequence

from sqlalchemy import tuple_
from sqlalchemy.orm import Session

from app.models.sale_order_detail import SaleOrderDetail

logger = logging.getLogger(__name__)

OrderKey = tuple[int, int, int]  # (comp_id, bra_id, soh_id)

# Σ live lines may exceed soh_total by this share before the order is flagged. soh_total includes IVA and the tax
# rate per line is not synced, so the check is one-sided: lines above the total can only be stale or duplicated.
TOTAL_TOLERANCE = Decimal("1.005")

# Orders per local-lines query (tuple IN list).
_CHUNK = 500


@dataclass
class OrderOutcome:
    """What the rule decided for one order."""

    key: OrderKey
    marked: list[int] = field(default_factory=list)
    skipped_reason: Optional[str] = None  # set when the order had candidates but the confirmation read failed
    full: list[dict] = field(default_factory=list)  # GBP's whole current line set of the order; empty when skipped


def order_key(record: Mapping[str, Any]) -> Optional[OrderKey]:
    comp_id, bra_id, soh_id = record.get("comp_id"), record.get("bra_id"), record.get("soh_id")
    if not all([comp_id, bra_id, soh_id, record.get("sod_id")]):
        return None
    return (int(comp_id), int(bra_id), int(soh_id))


def group_by_order(records: Iterable[Mapping[str, Any]]) -> dict[OrderKey, set[int]]:
    """The `sod_id`s of GBP's answer per order; records without a full key are ignored (the sync counts them as
    errors)."""
    orders: dict[OrderKey, set[int]] = {}
    for record in records:
        key = order_key(record)
        if key is not None:
            orders.setdefault(key, set()).add(int(record["sod_id"]))
    return orders


def missing_from(local: Iterable[int], returned: Iterable[int]) -> list[int]:
    """The local `sod_id`s that are not in GBP's answer for the same order.

    Against an incremental answer this only finds candidates; against the full per-order read it is the rule."""
    returned_ids = set(returned)
    return sorted(sod_id for sod_id in local if sod_id not in returned_ids)


def detail_tracking_values(record: Mapping[str, Any], parse_dt: Callable[[Optional[str]], Optional[datetime]]) -> dict:
    """The edit-tracking fields of a GBP line, plus the un-flag of a line GBP returned again."""
    return {
        "sod_isediting": record.get("sod_isEditing"),
        "sod_insertdate": parse_dt(record.get("sod_insertDate")),
        "sod_lastupdate": parse_dt(record.get("sod_lastUpdate")),
        "sod_item_id_origin": record.get("sod_item_id_origin"),
        "sod_superseded_at": None,
    }


def live_local_lines(db: Session, keys: Sequence[OrderKey]) -> dict[OrderKey, list[int]]:
    """The `sod_id`s of the unflagged local lines of `keys`, per order."""
    out: dict[OrderKey, list[int]] = {key: [] for key in keys}
    for start in range(0, len(keys), _CHUNK):
        chunk = keys[start : start + _CHUNK]
        rows = (
            db.query(SaleOrderDetail.comp_id, SaleOrderDetail.bra_id, SaleOrderDetail.soh_id, SaleOrderDetail.sod_id)
            .filter(
                tuple_(SaleOrderDetail.comp_id, SaleOrderDetail.bra_id, SaleOrderDetail.soh_id).in_(chunk),
                SaleOrderDetail.sod_superseded_at.is_(None),
            )
            .all()
        )
        for comp_id, bra_id, soh_id, sod_id in rows:
            out[(comp_id, bra_id, soh_id)].append(sod_id)
    return out


def mark(db: Session, key: OrderKey, sod_ids: Sequence[int], now: datetime) -> int:
    """Flag `sod_ids` of order `key` (only rows not flagged yet). Never deletes. Returns the rows flagged."""
    if not sod_ids:
        return 0
    comp_id, bra_id, soh_id = key
    return (
        db.query(SaleOrderDetail)
        .filter(
            SaleOrderDetail.comp_id == comp_id,
            SaleOrderDetail.bra_id == bra_id,
            SaleOrderDetail.soh_id == soh_id,
            SaleOrderDetail.sod_id.in_(list(sod_ids)),
            SaleOrderDetail.sod_superseded_at.is_(None),
        )
        .update({SaleOrderDetail.sod_superseded_at: now}, synchronize_session=False)
    )


def refresh_returned(
    db: Session,
    key: OrderKey,
    records: Sequence[Mapping[str, Any]],
    parse_dt: Callable[[Optional[str]], Optional[datetime]],
) -> None:
    """Store the tracking fields of the lines a per-order read returned and un-flag them (update only: inserting new
    lines is the sync's job)."""
    comp_id, bra_id, soh_id = key
    for record in records:
        db.query(SaleOrderDetail).filter(
            SaleOrderDetail.comp_id == comp_id,
            SaleOrderDetail.bra_id == bra_id,
            SaleOrderDetail.soh_id == soh_id,
            SaleOrderDetail.sod_id == int(record["sod_id"]),
        ).update(
            {getattr(SaleOrderDetail, k): v for k, v in detail_tracking_values(record, parse_dt).items()},
            synchronize_session=False,
        )


FetchOrder = Callable[[int, int], Awaitable[Optional[list[dict]]]]


def lines_of_order(records: Optional[Sequence[Mapping[str, Any]]], key: OrderKey) -> list[dict]:
    """The records of a per-order read that belong to `key` (the read filters by branch and order, not company)."""
    return [dict(r) for r in records or [] if order_key(r) == key]


async def read_resaved_orders(
    db: Session, returned_records: Sequence[Mapping[str, Any]], fetch_order: FetchOrder
) -> list[OrderOutcome]:
    """The orders of `returned_records` (an incremental GBP answer, already upserted and committed) with a local line
    GBP did not return, each with its full read. Writes nothing.

    No transaction stays open while GBP answers: it reads the local lines, picks the orders with candidates, ends the
    read transaction (commit) and only then does ONE `fetch_order(bra_id, soh_id)` read per such order.

    A failed read (exception or None) or one without lines of the order skips that order. Orders absent from
    `returned_records` are never read."""
    answer = group_by_order(returned_records)
    local = live_local_lines(db, list(answer))
    candidates = [key for key, returned in answer.items() if missing_from(local[key], returned)]
    db.commit()

    outcomes: list[OrderOutcome] = []
    for key in candidates:
        outcome = OrderOutcome(key)
        outcomes.append(outcome)
        try:
            outcome.full = lines_of_order(await fetch_order(key[1], key[2]), key)
        except Exception as exc:  # noqa: BLE001 - any failure of the read means "do not mark"
            outcome.skipped_reason = f"read failed: {type(exc).__name__}"
            logger.warning("superseded: order %s per-order read failed (%s); nothing marked", key, exc)
            continue
        if not outcome.full:
            outcome.skipped_reason = "read returned no line of the order"
            logger.warning("superseded: order %s per-order read returned no line; nothing marked", key)
    return outcomes


def flag_superseded_lines(
    db: Session,
    outcomes: Sequence[OrderOutcome],
    parse_dt: Callable[[Optional[str]], Optional[datetime]],
    now: Optional[datetime] = None,
) -> None:
    """Flags, in one short transaction (the caller commits), every unflagged local line missing from its order's full
    read, and fills in `marked`. Skipped orders are not touched."""
    now = now or datetime.now()
    for outcome in outcomes:
        if not outcome.full:
            continue
        refresh_returned(db, outcome.key, outcome.full, parse_dt)
        returned = (int(r["sod_id"]) for r in outcome.full)
        confirmed = missing_from(live_local_lines(db, [outcome.key])[outcome.key], returned)
        mark(db, outcome.key, confirmed, now)
        outcome.marked = confirmed


def lines_exceed_total(lines_total: Optional[Decimal], soh_total: Optional[Decimal]) -> bool:
    """True when Σ live `sod_qty · sod_price` exceeds the order total (with IVA) by more than the tolerance. Orders
    without a total (NULL or 0) are never flagged."""
    if soh_total is None or lines_total is None:
        return False
    soh_total = Decimal(str(soh_total))
    if soh_total <= 0:
        return False
    return Decimal(str(lines_total)) > soh_total * TOTAL_TOLERANCE
