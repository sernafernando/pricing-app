"""Superseded sale order lines: GBP re-saves an edited order with new line ids, our mirror keeps the old ones.

When an order is edited and saved, GBP inserts a new set of lines (new `sod_id`) and moves the old set to its history
table. Our mirror upserts by `(comp_id, bra_id, soh_id, sod_id)`, so it kept both sets and the Preparación screen
summed them ("10 routers y salía 20"). This module flags the old lines with `sod_superseded_at`; it never deletes a
row (owner: "gbp borra datos viejos ... si empezamos a borrar cosas que no devuelve vamos a vaciar por error nuestras
copias").

The rule, scoped to ONE order that GBP returned:

- a local line L is a candidate when its `sod_id` is not in GBP's answer for that order, it is not flagged yet, and
  the answer holds a line N with a higher `sod_id` of the same effective item (`coalesce(item_id,
  sod_item_id_origin)`); when L's effective item is NULL (combo parent, text line), N must also have a NULL effective
  item and the same `sod_priority`;
- an incremental answer may hold only part of an order's lines, so a candidate is confirmed against ONE per-order
  read (the full current line set) and the rule runs again on it. If that read fails or holds no line of the order,
  nothing is marked;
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


@dataclass(frozen=True)
class Line:
    """The fields the rule reads from one line, local or returned by GBP."""

    sod_id: int
    item: Optional[int]  # effective item: coalesce(item_id, sod_item_id_origin)
    priority: Optional[int]


@dataclass
class OrderOutcome:
    """What the rule decided for one order."""

    key: OrderKey
    marked: list[int] = field(default_factory=list)
    skipped_reason: Optional[str] = None  # set when the order had candidates but the confirmation read failed


def effective_item(item_id: Optional[int], item_id_origin: Optional[int]) -> Optional[int]:
    return item_id if item_id is not None else item_id_origin


def line_from_record(record: Mapping[str, Any]) -> Line:
    """A line of a GBP `scriptSaleOrderDetail` answer."""
    return Line(
        sod_id=int(record["sod_id"]),
        item=effective_item(record.get("item_id"), record.get("sod_item_id_origin")),
        priority=record.get("sod_priority"),
    )


def order_key(record: Mapping[str, Any]) -> Optional[OrderKey]:
    comp_id, bra_id, soh_id = record.get("comp_id"), record.get("bra_id"), record.get("soh_id")
    if not all([comp_id, bra_id, soh_id, record.get("sod_id")]):
        return None
    return (int(comp_id), int(bra_id), int(soh_id))


def group_by_order(records: Iterable[Mapping[str, Any]]) -> dict[OrderKey, list[Line]]:
    """GBP answer lines per order; records without a full key are ignored (the sync counts them as errors)."""
    orders: dict[OrderKey, list[Line]] = {}
    for record in records:
        key = order_key(record)
        if key is not None:
            orders.setdefault(key, []).append(line_from_record(record))
    return orders


def superseded_by(local: Iterable[Line], returned: Sequence[Line]) -> list[int]:
    """The `sod_id`s of the unflagged local lines that GBP's answer for the same order supersedes.

    `local` holds only lines not flagged yet; `returned` is GBP's answer for that order (all of it or part of it)."""
    returned_ids = {n.sod_id for n in returned}
    out = []
    for line in local:
        if line.sod_id in returned_ids:
            continue
        for newer in returned:
            if newer.sod_id <= line.sod_id:
                continue
            if line.item is not None and newer.item == line.item:
                out.append(line.sod_id)
                break
            if line.item is None and newer.item is None and newer.priority == line.priority:
                out.append(line.sod_id)
                break
    return sorted(out)


def detail_tracking_values(record: Mapping[str, Any], parse_dt: Callable[[Optional[str]], Optional[datetime]]) -> dict:
    """The edit-tracking fields of a GBP line, plus the un-flag of a line GBP returned again."""
    return {
        "sod_isediting": record.get("sod_isEditing"),
        "sod_insertdate": parse_dt(record.get("sod_insertDate")),
        "sod_lastupdate": parse_dt(record.get("sod_lastUpdate")),
        "sod_item_id_origin": record.get("sod_item_id_origin"),
        "sod_superseded_at": None,
    }


def live_local_lines(db: Session, keys: Sequence[OrderKey]) -> dict[OrderKey, list[Line]]:
    """The unflagged local lines of `keys`, per order."""
    out: dict[OrderKey, list[Line]] = {key: [] for key in keys}
    for start in range(0, len(keys), _CHUNK):
        chunk = keys[start : start + _CHUNK]
        rows = (
            db.query(
                SaleOrderDetail.comp_id,
                SaleOrderDetail.bra_id,
                SaleOrderDetail.soh_id,
                SaleOrderDetail.sod_id,
                SaleOrderDetail.item_id,
                SaleOrderDetail.sod_item_id_origin,
                SaleOrderDetail.sod_priority,
            )
            .filter(
                tuple_(SaleOrderDetail.comp_id, SaleOrderDetail.bra_id, SaleOrderDetail.soh_id).in_(chunk),
                SaleOrderDetail.sod_superseded_at.is_(None),
            )
            .all()
        )
        for comp_id, bra_id, soh_id, sod_id, item_id, origin, priority in rows:
            out[(comp_id, bra_id, soh_id)].append(Line(sod_id, effective_item(item_id, origin), priority))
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


async def mark_superseded_lines(
    db: Session,
    returned_records: Sequence[Mapping[str, Any]],
    fetch_order: FetchOrder,
    parse_dt: Callable[[Optional[str]], Optional[datetime]],
    now: Optional[datetime] = None,
) -> list[OrderOutcome]:
    """Apply the rule to every order with a line in `returned_records` (an incremental GBP answer, already upserted).

    An order with candidates gets ONE `fetch_order(bra_id, soh_id)` read; the rule runs again against it and only
    the lines still candidates are flagged. A failed read (exception or None) or one without lines of the order flags
    nothing for that order. Orders absent from `returned_records` are never read nor touched."""
    now = now or datetime.now()
    answer = group_by_order(returned_records)
    local = live_local_lines(db, list(answer))
    outcomes = []
    for key, returned in answer.items():
        if not superseded_by(local[key], returned):
            continue
        outcome = OrderOutcome(key)
        outcomes.append(outcome)
        try:
            full = lines_of_order(await fetch_order(key[1], key[2]), key)
        except Exception as exc:  # noqa: BLE001 - any failure of the read means "do not mark"
            outcome.skipped_reason = f"read failed: {type(exc).__name__}"
            logger.warning("superseded: order %s per-order read failed (%s); nothing marked", key, exc)
            continue
        if not full:
            outcome.skipped_reason = "read returned no line of the order"
            logger.warning("superseded: order %s per-order read returned no line; nothing marked", key)
            continue
        refresh_returned(db, key, full, parse_dt)
        confirmed = superseded_by(live_local_lines(db, [key])[key], [line_from_record(r) for r in full])
        mark(db, key, confirmed, now)
        outcome.marked = confirmed
    return outcomes


def lines_exceed_total(lines_total: Optional[Decimal], soh_total: Optional[Decimal]) -> bool:
    """True when Σ live `sod_qty · sod_price` exceeds the order total (with IVA) by more than the tolerance. Orders
    without a total (NULL or 0) are never flagged."""
    if soh_total is None or lines_total is None:
        return False
    soh_total = Decimal(str(soh_total))
    if soh_total <= 0:
        return False
    return Decimal(str(lines_total)) > soh_total * TOTAL_TOLERANCE
