"""`sync_sale_orders_all.sync_sale_order_detail` flags superseded order lines and never deletes
(odd/tasks/pedidos-doblados.md S2, S6, S8).

GBP re-saves an edited order with new line ids; the mirror kept both sets. A local line is flagged
(`sod_superseded_at`) only when GBP returned that same order in this run and the order's full per-order read (non-empty)
no longer holds it: replaced by a re-save, or removed on edit (owner L5). An order GBP did not return is never touched
(owner L3: GBP purges old data). Every case goes through the public sync function with a fake GBP
answer. Invented data: the 304647 shape (5 items 10/10/10/5/5 re-saved with new ids) under made-up ids.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal

import pytest

from app.models.sale_order_detail import SaleOrderDetail
from app.scripts import sync_sale_orders_all as sync

COMP, BRA = 1, 7
ORDER = 880001


class _Response:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self) -> None:
        if isinstance(self._data, Exception):
            raise self._data

    def json(self):
        return self._data


class FakeGBP:
    """Answers `scriptSaleOrderDetail`: the incremental call (`updateFromDate`) with `incremental`, a per-order call
    (`sohID` + `braID`) with `per_order[(bra, soh)]` (an Exception there makes the read fail)."""

    def __init__(self, incremental, per_order=None):
        self.incremental = incremental
        self.per_order = per_order or {}
        self.calls: list[dict] = []

    def client(self, *args, **kwargs):
        fake = self

        class _Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get(self, url, params=None):
                fake.calls.append(dict(params or {}))
                if "sohID" in (params or {}):
                    key = (int(params["braID"]), int(params["sohID"]))
                    answer = fake.per_order.get(key, [])
                    if isinstance(answer, Exception):
                        raise answer
                    return _Response(answer)
                return _Response(fake.incremental)

        return _Client()

    def order_reads(self) -> list[tuple[int, int]]:
        return [(int(c["braID"]), int(c["sohID"])) for c in self.calls if "sohID" in c]


def rec(sod_id, item_id, qty, priority, soh_id=ORDER, origin=None, editing=False, price=100, bra=BRA):
    """A GBP `scriptSaleOrderDetail` line (only the fields the sync maps)."""
    return {
        "comp_id": COMP,
        "bra_id": bra,
        "soh_id": soh_id,
        "sod_id": sod_id,
        "item_id": item_id,
        "sod_item_id_origin": origin,
        "sod_qty": qty,
        "sod_price": price,
        "sod_priority": priority,
        "sod_isEditing": editing,
        "sod_insertDate": "2026-11-30T15:18:39.957",
        "sod_lastUpdate": "2026-11-30T15:19:52.880",
    }


def seed(db, *records, superseded_at=None):
    """Local mirror rows as the old sync stored them (no tracking fields)."""
    for r in records:
        db.add(
            SaleOrderDetail(
                comp_id=r["comp_id"],
                bra_id=r["bra_id"],
                soh_id=r["soh_id"],
                sod_id=r["sod_id"],
                item_id=r["item_id"],
                sod_item_id_origin=r["sod_item_id_origin"],
                sod_qty=r["sod_qty"],
                sod_price=r["sod_price"],
                sod_priority=r["sod_priority"],
                sod_superseded_at=superseded_at,
            )
        )
    db.commit()


def run(db, monkeypatch, gbp: FakeGBP):
    monkeypatch.setattr(sync.httpx, "AsyncClient", gbp.client)
    return asyncio.run(sync.sync_sale_order_detail(db, days=3))


def lines(db, soh_id=ORDER):
    db.expire_all()
    rows = db.query(SaleOrderDetail).filter(SaleOrderDetail.soh_id == soh_id).order_by(SaleOrderDetail.sod_id).all()
    return {r.sod_id: r for r in rows}


def flagged(db, soh_id=ORDER) -> set[int]:
    return {sod_id for sod_id, r in lines(db, soh_id).items() if r.sod_superseded_at is not None}


OLD = [rec(101, 11, 10, 1), rec(102, 12, 10, 2), rec(103, 13, 10, 3), rec(104, 14, 5, 4), rec(105, 15, 5, 5)]
NEW = [rec(111, 11, 10, 1), rec(112, 12, 10, 2), rec(113, 13, 10, 3), rec(114, 14, 5, 4), rec(115, 15, 5, 5)]


def test_resaved_order_flags_the_old_generation_and_deletes_nothing(db, monkeypatch):
    """The 304647 pattern: same priority, same item, higher sod_id returned -> old lines flagged."""
    seed(db, *OLD, *NEW)
    gbp = FakeGBP(NEW, {(BRA, ORDER): NEW})

    run(db, monkeypatch, gbp)

    assert flagged(db) == {101, 102, 103, 104, 105}
    rows = lines(db)
    assert set(rows) == {101, 102, 103, 104, 105, 111, 112, 113, 114, 115}  # nothing deleted
    assert all(rows[s].sod_superseded_at is None for s in (111, 112, 113, 114, 115))
    assert sum(r.sod_qty for r in rows.values() if r.sod_superseded_at is None) == 40
    assert gbp.order_reads() == [(BRA, ORDER)]


def test_gbp_purged_old_data_marks_nothing(db, monkeypatch):
    """S8: GBP's answer does not hold the order (purged for space): its lines stay untouched and it is not read."""
    seed(db, *OLD, *NEW)
    other = [rec(900, 11, 1, 1, soh_id=880099)]
    gbp = FakeGBP(other, {(BRA, ORDER): NEW})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    assert len(lines(db)) == 10
    assert (BRA, ORDER) not in gbp.order_reads()


def test_empty_gbp_answer_marks_nothing(db, monkeypatch):
    seed(db, *OLD, *NEW)
    gbp = FakeGBP([], {(BRA, ORDER): NEW})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    assert len(lines(db)) == 10
    assert gbp.order_reads() == []


@pytest.mark.parametrize("confirmation", [RuntimeError("gbp down"), [], [rec(999, 11, 1, 1, soh_id=880077)]])
def test_failed_or_empty_confirmation_read_marks_nothing(db, monkeypatch, confirmation):
    """S2/S8: a candidate is confirmed by one per-order read; a failed read, or one with no line of the order, marks
    nothing for that order."""
    seed(db, *OLD, *NEW)
    gbp = FakeGBP(NEW, {(BRA, ORDER): confirmation})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    assert len(lines(db)) == 10


def test_partial_incremental_answer_is_confirmed_against_the_full_order(db, monkeypatch):
    """Class B: the same item on two lines on purpose. The incremental answer holds only the newer one, so the older
    is a candidate; the per-order read returns both, so nothing is flagged."""
    both = [rec(201, 646, 1, 1), rec(202, 646, 1, 2)]
    seed(db, *both)
    gbp = FakeGBP([both[1]], {(BRA, ORDER): both})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    assert gbp.order_reads() == [(BRA, ORDER)]


def test_combo_lines_all_returned_are_not_marked(db, monkeypatch):
    """Class A: an item sold alone and inside a combo (parent line: item_id NULL), and the same combo twice."""
    combo = [
        rec(301, 20, 1, 1),  # item 20 alone
        rec(302, None, 1, 2, origin=70),  # combo parent
        rec(303, 20, 1, 2),  # item 20 inside the combo
        rec(304, 21, 1, 2),
        rec(305, None, 1, 3, origin=70),  # the same combo again
        rec(306, 20, 1, 3),
        rec(307, 21, 1, 3),
    ]
    seed(db, *combo)
    gbp = FakeGBP(combo, {(BRA, ORDER): combo})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    assert gbp.order_reads() == []  # every local line was returned: no candidate, no read


def test_generation_with_renumbered_priority_is_marked(db, monkeypatch):
    """Class C: the edit gave the line a new priority (qty 1 -> 2); only the newest is live in GBP."""
    old, new = rec(401, 50, 1, 1), rec(405, 50, 2, 3)
    seed(db, old, new)
    gbp = FakeGBP([new], {(BRA, ORDER): [new]})

    run(db, monkeypatch, gbp)

    assert flagged(db) == {401}


def test_text_lines_missing_from_the_full_order_are_marked(db, monkeypatch):
    """Text lines (no item) GBP no longer holds for a returned order are marked, whatever their priority."""
    old_text, other_text = rec(501, None, 1, 7), rec(502, None, 1, 8)
    new_text = rec(511, None, 1, 7)
    seed(db, old_text, other_text, new_text)
    gbp = FakeGBP([new_text], {(BRA, ORDER): [new_text]})

    run(db, monkeypatch, gbp)

    assert flagged(db) == {501, 502}


def test_line_removed_on_edit_is_marked_when_gbp_returned_the_whole_order(db, monkeypatch):
    """Owner L5 (rule 3): an item removed from the order in GBP. The order is in this run's answer and the full
    per-order read (non-empty) no longer holds that line, so it is marked; nothing is deleted."""
    kept, removed = rec(601, 60, 2, 1), rec(602, 61, 3, 2)
    seed(db, kept, removed)
    gbp = FakeGBP([kept], {(BRA, ORDER): [kept]})

    run(db, monkeypatch, gbp)

    assert flagged(db) == {602}
    assert set(lines(db)) == {601, 602}
    assert gbp.order_reads() == [(BRA, ORDER)]


def test_removed_line_of_an_order_gbp_did_not_return_is_untouched(db, monkeypatch):
    """Rule 3 never acts on absence alone: an order missing from GBP's answer is neither read nor marked."""
    kept, removed = rec(601, 60, 2, 1), rec(602, 61, 3, 2)
    seed(db, kept, removed)
    gbp = FakeGBP([rec(900, 11, 1, 1, soh_id=880099)], {(BRA, ORDER): [kept]})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    assert (BRA, ORDER) not in gbp.order_reads()


@pytest.mark.parametrize("full_read", [[], RuntimeError("gbp down")])
def test_removed_line_with_an_empty_or_failed_full_read_is_untouched(db, monkeypatch, full_read):
    """Rule 3 needs a non-empty full read of the order: an empty or failed one marks nothing."""
    kept, removed = rec(601, 60, 2, 1), rec(602, 61, 3, 2)
    seed(db, kept, removed)
    gbp = FakeGBP([kept], {(BRA, ORDER): full_read})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()


def test_editing_order_with_both_generations_returned_marks_nothing(db, monkeypatch):
    """isEditing coexistence: during the edit GBP returns both sets, the old one with isEditing true."""
    old = [dict(r, sod_isEditing=True) for r in OLD]
    seed(db, *OLD, *NEW)
    gbp = FakeGBP(old + NEW, {(BRA, ORDER): old + NEW})

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()
    rows = lines(db)
    assert rows[101].sod_isediting is True
    assert rows[111].sod_isediting is False


def test_a_flagged_line_gbp_returns_again_is_cleared(db, monkeypatch):
    seed(db, OLD[0], superseded_at=datetime(2026, 11, 30, 16, 0))
    gbp = FakeGBP([OLD[0]])

    run(db, monkeypatch, gbp)

    assert flagged(db) == set()


def test_the_sync_stores_the_edit_tracking_fields(db, monkeypatch):
    gbp = FakeGBP([rec(601, 11, 3, 1, editing=True)])

    run(db, monkeypatch, gbp)

    row = lines(db)[601]
    assert row.sod_isediting is True
    assert row.sod_insertdate == datetime(2026, 11, 30, 15, 18, 39, 957000)
    assert row.sod_lastupdate == datetime(2026, 11, 30, 15, 19, 52, 880000)
    assert row.sod_priority == 1
    assert row.sod_qty == Decimal("3")
    assert row.sod_superseded_at is None


def test_lines_of_another_branch_with_the_same_order_number_are_untouched(db, monkeypatch):
    """The rule is scoped by (comp_id, bra_id, soh_id): the same soh_id in another branch is another order."""
    other_branch = [dict(r, bra_id=BRA + 1) for r in OLD]
    seed(db, *other_branch, *NEW)
    gbp = FakeGBP(NEW, {(BRA, ORDER): NEW})

    run(db, monkeypatch, gbp)

    db.expire_all()
    rows = db.query(SaleOrderDetail).filter(SaleOrderDetail.bra_id == BRA + 1).all()
    assert len(rows) == 5 and all(r.sod_superseded_at is None for r in rows)


def test_no_transaction_stays_open_while_gbp_answers(db):
    """The per-order reads run with the session's transaction closed (a background sync must not hold a pooled
    connection idle in transaction while GBP answers); the flags are written afterwards."""
    from app.services.sale_orders.superseded import flag_superseded_lines, read_resaved_orders

    kept, removed = rec(601, 60, 2, 1), rec(602, 61, 3, 2)
    seed(db, kept, removed)
    open_during_read = []

    async def fetch_order(bra, soh):
        open_during_read.append(db.in_transaction())
        return [kept]

    flag_superseded_lines(db, asyncio.run(read_resaved_orders(db, [kept], fetch_order)), sync.parse_dt)
    db.commit()

    assert open_during_read == [False]
    assert flagged(db) == {602}
