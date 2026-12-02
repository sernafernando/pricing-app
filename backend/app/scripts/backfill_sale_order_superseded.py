"""One-off backfill: flag the order lines GBP superseded before the sync learned to (sod_superseded_at).

GBP re-saves an edited order with new line ids (and drops the lines removed on edit); the mirror kept the old lines,
so Preparación summed them. The
sync now flags old lines as it goes (app/services/sale_orders/superseded.py); this script applies the same rule to the
open orders already in the mirror: one `scriptSaleOrderDetail` read per order (`sohID` + `braID`, the full live line
set), sequential and rate-limited.

    python -m app.scripts.backfill_sale_order_superseded                       # dry-run: prints, writes nothing
    python -m app.scripts.backfill_sale_order_superseded --bra 1 --soh 304647  # one order
    python -m app.scripts.backfill_sale_order_superseded --limit 50 --sleep 0.5
    python -m app.scripts.backfill_sale_order_superseded --apply               # backup table first, then writes
    python -m app.scripts.backfill_sale_order_superseded --rollback tb_sale_order_detail_superseded_backup_202612021530

- Dry-run (default) prints per order `bra/soh: lines, would_mark, already_marked, lineas_superan_total before->after`
  and the totals. It writes nothing.
- `--apply` first copies the current flag, edit-tracking and sod_item_id_origin columns of every row it will touch (the lines it flags
  and the lines GBP returned) into `tb_sale_order_detail_superseded_backup_<YYYYMMDDHHMM>`, then writes one
  transaction per batch of orders.
- `--rollback <table>` puts those five columns back from that backup. The backup table is kept.
- Never deletes a row. An order whose read fails or returns no line of it (GBP purged it) is skipped untouched.

NOT run in production as part of this change (pedidos-doblados S7): the owner decides when.
"""

import sys
import os
from pathlib import Path

if __name__ == "__main__":
    backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

    from dotenv import load_dotenv

    load_dotenv(dotenv_path=Path(backend_path) / ".env")

import argparse
import asyncio
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy import text, tuple_
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader, presente_en_gbp
from app.scripts.sync_sale_orders_all import fetch_order_detail, parse_dt
from app.services.sale_orders.superseded import (
    OrderKey,
    lines_exceed_total,
    lines_of_order,
    mark,
    refresh_returned,
    missing_from,
)

BACKUP_PREFIX = "tb_sale_order_detail_superseded_backup_"
BACKUP_NAME = re.compile(rf"^{BACKUP_PREFIX}\d{{12}}$")
BATCH = 50  # orders per write transaction
_KEY_CHUNK = 500


@dataclass
class OrderPlan:
    key: OrderKey
    lines: int = 0
    already_marked: int = 0
    would_mark: tuple[int, ...] = ()
    returned: tuple[dict, ...] = ()
    exceeds_before: bool = False
    exceeds_after: bool = False
    skipped: Optional[str] = None


def _orders(db: Session, bra: Optional[int], soh: Optional[int], limit: Optional[int]) -> list[tuple[OrderKey, object]]:
    """Open orders (header rows) with at least one local line, and their soh_total."""
    query = db.query(
        SaleOrderHeader.comp_id, SaleOrderHeader.bra_id, SaleOrderHeader.soh_id, SaleOrderHeader.soh_total
    ).filter(presente_en_gbp())
    if bra is not None:
        query = query.filter(SaleOrderHeader.bra_id == bra)
    if soh is not None:
        query = query.filter(SaleOrderHeader.soh_id == soh)
    has_lines = (
        db.query(SaleOrderDetail.sod_id)
        .filter(
            SaleOrderDetail.comp_id == SaleOrderHeader.comp_id,
            SaleOrderDetail.bra_id == SaleOrderHeader.bra_id,
            SaleOrderDetail.soh_id == SaleOrderHeader.soh_id,
        )
        .exists()
    )
    query = query.filter(has_lines).order_by(SaleOrderHeader.bra_id, SaleOrderHeader.soh_id)
    if limit:
        query = query.limit(limit)
    return [((c, b, s), total) for c, b, s, total in query.all()]


def _plan(db: Session, key: OrderKey, soh_total, records: list[dict]) -> OrderPlan:
    comp_id, bra_id, soh_id = key
    rows = (
        db.query(
            SaleOrderDetail.sod_id,
            SaleOrderDetail.sod_qty,
            SaleOrderDetail.sod_price,
            SaleOrderDetail.sod_superseded_at,
        )
        .filter(SaleOrderDetail.comp_id == comp_id, SaleOrderDetail.bra_id == bra_id, SaleOrderDetail.soh_id == soh_id)
        .all()
    )
    live = [r for r in rows if r.sod_superseded_at is None]
    would_mark = missing_from([r.sod_id for r in live], (int(r["sod_id"]) for r in records))

    def total(lines) -> Decimal:
        return sum((Decimal(str(r.sod_qty or 0)) * Decimal(str(r.sod_price or 0)) for r in lines), Decimal(0))

    return OrderPlan(
        key=key,
        lines=len(rows),
        already_marked=len(rows) - len(live),
        would_mark=tuple(would_mark),
        returned=tuple(records),
        exceeds_before=lines_exceed_total(total(live), soh_total),
        exceeds_after=lines_exceed_total(total(r for r in live if r.sod_id not in set(would_mark)), soh_total),
    )


async def build_plans(db: Session, orders, sleep: float) -> list[OrderPlan]:
    """Read every order from GBP first, with no transaction open (the order list only read: its transaction ends
    here), then plan each order against the local lines."""
    db.rollback()
    fetched: list[tuple[OrderKey, object, Optional[list[dict]], Optional[str]]] = []
    for n, (key, soh_total) in enumerate(orders):
        if n and sleep:
            await asyncio.sleep(sleep)
        try:
            records = lines_of_order(await fetch_order_detail(key[1], key[2]), key)
        except Exception as exc:  # noqa: BLE001 - any failure of the read means "do not touch this order"
            fetched.append((key, soh_total, None, f"read failed: {type(exc).__name__}"))
            continue
        fetched.append((key, soh_total, records, None if records else "read returned no line of the order"))
    return [
        OrderPlan(key, skipped=skipped) if skipped else _plan(db, key, soh_total, records)
        for key, soh_total, records, skipped in fetched
    ]


def _print(plans: Sequence[OrderPlan], applying: bool) -> None:
    for p in plans:
        bra_soh = f"{p.key[1]}/{p.key[2]}"
        if p.skipped:
            print(f"{bra_soh}: skipped ({p.skipped})")
        else:
            print(
                f"{bra_soh}: lines={p.lines} would_mark={len(p.would_mark)} already_marked={p.already_marked} "
                f"lineas_superan_total {p.exceeds_before}->{p.exceeds_after}"
            )
    read = [p for p in plans if not p.skipped]
    print(
        f"TOTAL orders={len(plans)} read={len(read)} skipped={len(plans) - len(read)} "
        f"would_mark={sum(len(p.would_mark) for p in read)} already_marked={sum(p.already_marked for p in read)} "
        f"lineas_superan_total {sum(p.exceeds_before for p in read)}->{sum(p.exceeds_after for p in read)}"
    )
    print("APPLY" if applying else "DRY-RUN: nothing written (use --apply)")


def _touched(plans: Sequence[OrderPlan]) -> list[tuple[int, int, int, int]]:
    out = set()
    for p in plans:
        if p.skipped:
            continue
        out.update((*p.key, sod_id) for sod_id in p.would_mark)
        out.update((*p.key, int(r["sod_id"])) for r in p.returned)
    return sorted(out)


def _backup(db: Session, plans: Sequence[OrderPlan]) -> str:
    """Create the backup table with the current values of every row the apply will touch, committed before any
    write. CREATE TABLE (no IF NOT EXISTS): a second apply in the same minute fails here, before writing."""
    table = f"{BACKUP_PREFIX}{datetime.now():%Y%m%d%H%M}"
    db.execute(
        text(
            f"CREATE TABLE {table} (comp_id INTEGER NOT NULL, bra_id INTEGER NOT NULL, soh_id BIGINT NOT NULL, "
            "sod_id BIGINT NOT NULL, sod_superseded_at TIMESTAMP, sod_isediting BOOLEAN, sod_insertdate TIMESTAMP, "
            "sod_lastupdate TIMESTAMP, sod_item_id_origin INTEGER, PRIMARY KEY (comp_id, bra_id, soh_id, sod_id))"
        )
    )
    touched = _touched(plans)
    for start in range(0, len(touched), _KEY_CHUNK):
        chunk = touched[start : start + _KEY_CHUNK]
        rows = (
            db.query(
                SaleOrderDetail.comp_id,
                SaleOrderDetail.bra_id,
                SaleOrderDetail.soh_id,
                SaleOrderDetail.sod_id,
                SaleOrderDetail.sod_superseded_at,
                SaleOrderDetail.sod_isediting,
                SaleOrderDetail.sod_insertdate,
                SaleOrderDetail.sod_lastupdate,
                SaleOrderDetail.sod_item_id_origin,
            )
            .filter(
                tuple_(
                    SaleOrderDetail.comp_id, SaleOrderDetail.bra_id, SaleOrderDetail.soh_id, SaleOrderDetail.sod_id
                ).in_(chunk)
            )
            .all()
        )
        if rows:
            db.execute(
                text(
                    f"INSERT INTO {table} VALUES (:comp_id, :bra_id, :soh_id, :sod_id, :sod_superseded_at, "
                    ":sod_isediting, :sod_insertdate, :sod_lastupdate, :sod_item_id_origin)"
                ),
                [dict(r._mapping) for r in rows],
            )
    db.commit()
    return table


def _apply(db: Session, plans: Sequence[OrderPlan]) -> int:
    now = datetime.now()
    todo = [p for p in plans if not p.skipped]
    marked = 0
    for start in range(0, len(todo), BATCH):
        for p in todo[start : start + BATCH]:
            refresh_returned(db, p.key, p.returned, parse_dt)
            marked += mark(db, p.key, p.would_mark, now)
        db.commit()
    return marked


def rollback(db: Session, table: str) -> int:
    """Put the flag, edit-tracking and sod_item_id_origin columns back from a backup table. Returns the rows restored."""
    restored = db.execute(
        text(
            f"UPDATE tb_sale_order_detail d SET sod_superseded_at = b.sod_superseded_at, "
            "sod_isediting = b.sod_isediting, sod_insertdate = b.sod_insertdate, sod_lastupdate = b.sod_lastupdate, "
            "sod_item_id_origin = b.sod_item_id_origin "
            f"FROM {table} b WHERE d.comp_id = b.comp_id AND d.bra_id = b.bra_id AND d.soh_id = b.soh_id "
            "AND d.sod_id = b.sod_id"
        )
    ).rowcount
    db.commit()
    return restored


async def run(args: argparse.Namespace) -> int:
    db = SessionLocal()
    try:
        if args.rollback:
            if not BACKUP_NAME.match(args.rollback):
                print(f"Not a backup table of this script: {args.rollback!r}")
                return 2
            print(f"Restored {rollback(db, args.rollback)} rows from {args.rollback}")
            return 0
        orders = _orders(db, args.bra, args.soh, args.limit)
        plans = await build_plans(db, orders, args.sleep)
        db.rollback()  # the plan only read: end its transaction before anything else
        _print(plans, args.apply)
        if args.apply:
            table = _backup(db, plans)
            print(f"Backup: {table} ({len(_touched(plans))} rows)")
            print(f"Marked: {_apply(db, plans)} lines")
        return 0
    finally:
        db.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Flag sale order lines GBP superseded (one-off backfill)")
    parser.add_argument("--apply", action="store_true", help="write (default: dry-run)")
    parser.add_argument("--rollback", metavar="BACKUP_TABLE", help="restore the columns from a backup table")
    parser.add_argument("--bra", type=int, help="only this branch")
    parser.add_argument("--soh", type=int, help="only this order number")
    parser.add_argument("--limit", type=int, help="at most N orders")
    parser.add_argument("--sleep", type=float, default=0.2, help="seconds between GBP reads (default 0.2)")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
