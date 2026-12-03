"""`backfill_sale_order_superseded` (odd/tasks/pedidos-doblados.md S7, S8): a one-off script that flags the order lines
GBP superseded before the sync learned to, with the same shared rule, one per-order GBP read per open order.

Dry-run by default (prints per order and totals, writes nothing); `--apply` first copies the old values of every row
it will touch into a backup table, then writes; `--rollback <table>` restores them. Never deletes. Driven through the
script's `main(argv)` with a fake GBP read, on a throwaway Postgres schema. Invented data (the 304647 shape).
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.scripts import backfill_sale_order_superseded as backfill
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

COMP, BRA = 1, 7
RESAVED, CLEAN, PURGED, FAILING, OTHER_BRA = 880001, 880002, 880003, 880004, 880005
SHAPE = [(11, 10), (12, 10), (13, 10), (14, 5), (15, 5)]
OLD_FLAG = datetime(2026, 11, 1, 9, 0)


def rec(soh_id, sod_id, item_id, qty, priority, editing=False, bra=BRA, origin=None):
    return {
        "comp_id": COMP,
        "bra_id": bra,
        "soh_id": soh_id,
        "sod_id": sod_id,
        "item_id": item_id,
        "sod_item_id_origin": origin,
        "sod_qty": qty,
        "sod_price": 100,
        "sod_priority": priority,
        "sod_isEditing": editing,
        "sod_insertDate": "2026-11-30T15:18:39.957",
        "sod_lastUpdate": "2026-11-30T15:19:52.880",
    }


# origin differs from the stored NULL, so a rollback must put sod_item_id_origin back too
NEW = [rec(RESAVED, 110 + n, item, qty, n, origin=900 + n) for n, (item, qty) in enumerate(SHAPE, start=1)]
GBP = {
    (BRA, RESAVED): NEW,
    (BRA, CLEAN): [rec(CLEAN, 201, 11, 2, 1), rec(CLEAN, 202, 12, 3, 2)],
    (BRA, PURGED): [],  # GBP purged the order: nothing to compare against
    (BRA, FAILING): RuntimeError("gbp down"),
    (BRA + 1, OTHER_BRA): [rec(OTHER_BRA, 801, 11, 1, 1, bra=BRA + 1)],
}


class FakeRead:
    def __init__(self):
        self.calls: list[tuple[int, int]] = []

    async def __call__(self, bra_id: int, soh_id: int):
        self.calls.append((bra_id, soh_id))
        answer = GBP.get((bra_id, soh_id), [])
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture()
def engine() -> Iterator[Engine]:
    with throwaway_schema("sod_backfill", [SaleOrderHeader.__table__, SaleOrderDetail.__table__]) as eng:
        yield eng


@pytest.fixture()
def world(engine, monkeypatch) -> FakeRead:
    Session = sessionmaker(bind=engine)
    with Session() as db:

        def header(soh_id, total, bra=BRA):
            db.add(SaleOrderHeader(comp_id=COMP, bra_id=bra, soh_id=soh_id, soh_total=total, ssos_id=20))

        def line(soh_id, sod_id, item, qty, prio, flag=None, bra=BRA):
            db.add(
                SaleOrderDetail(
                    comp_id=COMP,
                    bra_id=bra,
                    soh_id=soh_id,
                    sod_id=sod_id,
                    item_id=item,
                    sod_qty=qty,
                    sod_price=100,
                    sod_priority=prio,
                    sod_superseded_at=flag,
                )
            )

        header(RESAVED, Decimal("4420"))
        for n, (item, qty) in enumerate(SHAPE, start=1):
            line(RESAVED, 100 + n, item, qty, n)
            line(RESAVED, 110 + n, item, qty, n)
        line(RESAVED, 99, 16, 1, 9, flag=OLD_FLAG)  # flagged by an earlier run
        header(CLEAN, Decimal("553"))
        line(CLEAN, 201, 11, 2, 1)
        line(CLEAN, 202, 12, 3, 2)
        for soh_id in (PURGED, FAILING):
            header(soh_id, Decimal("221"))
            line(soh_id, 1, 11, 1, 1)
            line(soh_id, 2, 11, 1, 1)
        header(OTHER_BRA, Decimal("110"), bra=BRA + 1)
        line(OTHER_BRA, 801, 11, 1, 1, bra=BRA + 1)
        db.commit()
    read = FakeRead()
    monkeypatch.setattr(backfill, "SessionLocal", Session)
    monkeypatch.setattr(backfill, "fetch_order_detail", read)
    return read


def snapshot(engine) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text(
                    "SELECT bra_id, soh_id, sod_id, sod_superseded_at, sod_isediting, sod_insertdate, sod_lastupdate, "
                    "sod_item_id_origin "
                    "FROM tb_sale_order_detail ORDER BY bra_id, soh_id, sod_id"
                )
            )
        ]


def backups(engine) -> list[str]:
    return [t for t in inspect(engine).get_table_names() if t.startswith("tb_sale_order_detail_superseded_backup_")]


def flagged(engine, soh_id) -> set[int]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT sod_id FROM tb_sale_order_detail WHERE soh_id = :s AND sod_superseded_at IS NOT NULL"),
            {"s": soh_id},
        )
        return {r[0] for r in rows}


def test_dry_run_reports_per_order_and_writes_nothing(engine, world, capsys):
    before = snapshot(engine)

    assert backfill.main(["--sleep", "0"]) == 0

    out = capsys.readouterr().out
    assert f"{BRA}/{RESAVED}: lines=11 would_mark=5 already_marked=1 lineas_superan_total True->False" in out
    assert f"{BRA}/{CLEAN}: lines=2 would_mark=0 already_marked=0 lineas_superan_total False->False" in out
    assert f"{BRA}/{PURGED}: skipped (read returned no line of the order)" in out
    assert f"{BRA}/{FAILING}: skipped (read failed: RuntimeError)" in out
    assert re.search(r"TOTAL orders=5 read=3 skipped=2 would_mark=5 already_marked=1 lineas_superan_total 1->0", out)
    assert "DRY-RUN" in out
    assert snapshot(engine) == before
    assert backups(engine) == []


def test_apply_backs_up_then_flags_and_never_deletes(engine, world, capsys):
    before = snapshot(engine)

    assert backfill.main(["--apply", "--sleep", "0"]) == 0

    assert flagged(engine, RESAVED) == {99, 101, 102, 103, 104, 105}
    assert flagged(engine, CLEAN) == set()
    assert flagged(engine, PURGED) == set() and flagged(engine, FAILING) == set()  # GBP purged / failed: untouched
    after = snapshot(engine)
    assert [r[:3] for r in after] == [r[:3] for r in before]  # same rows: nothing deleted
    # The lines GBP returned got their tracking fields (an earlier flag on them would be cleared).
    live = {r[2]: r for r in after if r[1] == RESAVED and r[2] > 110}
    assert all(r[4] is False and r[6] == datetime(2026, 11, 30, 15, 19, 52, 880000) for r in live.values())
    # Old flag of 99 kept as it was (not touched by this run).
    assert {r[2]: r[3] for r in after if r[1] == RESAVED}[99] == OLD_FLAG

    [table] = backups(engine)
    assert re.fullmatch(r"tb_sale_order_detail_superseded_backup_\d{12}", table)
    with engine.connect() as conn:
        saved = {tuple(r) for r in conn.execute(text(f"SELECT bra_id, soh_id, sod_id FROM {table}"))}
    touched = {(BRA, RESAVED, s) for s in (101, 102, 103, 104, 105, 111, 112, 113, 114, 115)}
    touched |= {(BRA, CLEAN, 201), (BRA, CLEAN, 202), (BRA + 1, OTHER_BRA, 801)}
    assert saved == touched
    assert table in capsys.readouterr().out


def test_rollback_restores_every_touched_row(engine, world, capsys):
    before = snapshot(engine)
    backfill.main(["--apply", "--sleep", "0"])
    [table] = backups(engine)
    assert snapshot(engine) != before

    assert backfill.main(["--rollback", table]) == 0

    assert snapshot(engine) == before
    assert backups(engine) == [table]  # the backup stays for audit


def test_rollback_refuses_a_table_that_is_not_a_backup(engine, world):
    before = snapshot(engine)

    assert backfill.main(["--rollback", "tb_sale_order_detail; DROP TABLE x"]) == 2

    assert snapshot(engine) == before


def test_bra_and_soh_limit_the_orders_read(engine, world, capsys):
    assert backfill.main(["--bra", str(BRA), "--soh", str(RESAVED), "--sleep", "0"]) == 0
    assert world.calls == [(BRA, RESAVED)]

    world.calls.clear()
    assert backfill.main(["--limit", "2", "--sleep", "0"]) == 0
    assert len(world.calls) == 2


def test_line_removed_on_edit_is_marked_by_the_backfill(engine, world, monkeypatch):
    """Owner L5 (rule 3): GBP's full read of the order (non-empty) no longer holds a line -> the backfill marks it."""
    removed_on_edit = 880006
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(SaleOrderHeader(comp_id=COMP, bra_id=BRA, soh_id=removed_on_edit, soh_total=Decimal("500"), ssos_id=20))
        for sod_id, item in ((1, 11), (2, 12)):
            db.add(
                SaleOrderDetail(
                    comp_id=COMP,
                    bra_id=BRA,
                    soh_id=removed_on_edit,
                    sod_id=sod_id,
                    item_id=item,
                    sod_qty=1,
                    sod_price=100,
                    sod_priority=sod_id,
                )
            )
        db.commit()
    monkeypatch.setitem(GBP, (BRA, removed_on_edit), [rec(removed_on_edit, 1, 11, 1, 1)])

    assert backfill.main(["--apply", "--bra", str(BRA), "--soh", str(removed_on_edit), "--sleep", "0"]) == 0

    assert flagged(engine, removed_on_edit) == {2}
