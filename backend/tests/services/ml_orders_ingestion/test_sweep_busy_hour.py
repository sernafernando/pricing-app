"""The nightly sweep against a search that filters by the WHOLE hour, as ML answered on 2026-12-29: `from` goes down to
its hour, `to` goes UP to the next one and includes it. 19:00 to 19:59:59.999 gave 982 orders: 494 of the 19 h and 488
of the 20 h; 19:00 to 19:00 gave the 494."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache

import pytest

from app.core.config import settings
from app.models.ml_orders_ops import MlOpsSyncCursor, MlOrdersOps
from app.services.ml_orders_ingestion import sweep_service
from app.services.ml_webhook_client import ml_webhook_client

SELLER = 999
PAGE = 51  # what ML really sends
ML_OFFSET_LIMIT = 1000
HOUR = timedelta(hours=1)


def _hour(value: datetime) -> datetime:
    return value.replace(minute=0, second=0, microsecond=0)


@lru_cache(maxsize=None)
def _hour_of(value: str) -> datetime:
    return _hour(datetime.fromisoformat(value))


def _hour_up(value: datetime) -> datetime:
    return value if value == _hour(value) else _hour(value) + HOUR


NOW_HOUR = _hour(datetime.now(timezone.utc))
BUSY = NOW_HOUR - 5 * HOUR


def _order(order_id: int, updated: datetime, created: datetime) -> dict:
    return {
        "id": order_id,
        "status": "paid",
        "date_created": created.isoformat(),
        "date_last_updated": updated.isoformat(),
        "seller": {"id": SELLER},
        "buyer": {"id": 1, "nickname": "x"},
        "order_items": [],
    }


class FakeMl:
    def __init__(self, orders: list[dict]):
        self.orders = orders
        self.calls: list[tuple] = []
        self.before_call = lambda ml: None
        self.ignores_creation = False

    @staticmethod
    def _between(value: str, start: datetime | None, end: datetime | None) -> bool:
        moment = _hour_of(value)
        return (start is None or _hour(start) <= moment) and (end is None or moment <= _hour_up(end))

    async def search_orders(self, seller_id, date_from, date_to, offset=0, created_from=None, created_to=None):
        self.calls.append((date_from, date_to, offset, created_from, created_to))
        self.before_call(self)
        if offset + PAGE > ML_OFFSET_LIMIT:
            return None
        if self.ignores_creation:
            created_from = created_to = None
        found = [
            order
            for order in self.orders
            if self._between(order["date_last_updated"], date_from, date_to)
            and self._between(order["date_created"], created_from, created_to)
        ]
        return {"results": found[offset : offset + PAGE], "paging": {"total": len(found), "limit": PAGE}}


@pytest.fixture(autouse=True)
def _sweep_on_the_test_db(db, monkeypatch):
    class _Ctx:
        def __enter__(self):
            return db

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(sweep_service, "get_background_db", lambda: _Ctx())
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_WINDOW_DAYS", 90)


@pytest.fixture()
def ml(monkeypatch):
    def _install(orders: list[dict]) -> FakeMl:
        fake = FakeMl(orders)
        monkeypatch.setattr(ml_webhook_client, "search_orders", fake.search_orders)
        return fake

    return _install


def _busy_hour(count: int, created_step: timedelta = timedelta(minutes=30)) -> list[dict]:
    return [_order(i, BUSY + timedelta(seconds=i % 3600), BUSY - created_step * i) for i in range(1, count + 1)]


def _listed(ml_fake: FakeMl, date_from: datetime, date_to: datetime) -> tuple[list[tuple], list[int]]:
    events = list(sweep_service.iter_window_events(SELLER, date_from, date_to))
    return events, [order["id"] for event in events if event[0] == "page" for order in event[1]]


def _skipped_rows(db) -> list[MlOpsSyncCursor]:
    return [row for row in db.query(MlOpsSyncCursor).all() if row.name.startswith("sweep_skipped:")]


class TestWholeHours:
    def test_windows_start_and_split_on_the_hour_and_never_repeat_one(self, ml):
        orders = [
            _order(i, NOW_HOUR - (i % 6 + 1) * HOUR + timedelta(minutes=20), NOW_HOUR - 7 * HOUR)
            for i in range(1, 2401)
        ]
        fake = ml(orders)
        events, ids = _listed(fake, NOW_HOUR - 6 * HOUR + timedelta(minutes=9, seconds=38), NOW_HOUR)

        assert sorted(ids) == list(range(1, 2401))  # each one once, minutes 0 to 9 of the first hour included
        assert {_hour(call[0]) for call in fake.calls} == {call[0] for call in fake.calls}
        checkpoints = [event[1] for event in events if event[0] == "checkpoint"]
        assert checkpoints == sorted(checkpoints) and checkpoints[-1] == NOW_HOUR
        assert all(_hour(moment) == moment for moment in checkpoints)

    def test_the_end_is_sent_inside_its_own_hour(self, ml):
        """One hour alone is from = to = HH:00; anything later brings the next hour too."""
        fake = ml([_order(1, BUSY, BUSY), _order(2, BUSY + HOUR, BUSY)])
        _, ids = _listed(fake, BUSY, BUSY + HOUR)
        assert ids == [1]
        assert fake.calls[0][:2] == (BUSY, BUSY)

    def test_the_hour_that_failed_on_28_12_needs_no_split(self, ml):
        fake = ml([_order(i, BUSY if i <= 494 else BUSY + HOUR, BUSY - HOUR) for i in range(1, 983)])
        events, ids = _listed(fake, BUSY, BUSY + 2 * HOUR)
        assert sorted(ids) == list(range(1, 983))
        assert all(call[3] is None for call in fake.calls)
        assert not [event for event in events if event[0] == "unenumerable"]

    def test_two_busy_days_fit_in_the_calls_of_one_pass(self, ml):
        """28/12 had some 500 orders an hour at its peak; here every hour of 48 has 600."""
        fake = ml([_order(i, NOW_HOUR - (i % 48 + 1) * HOUR, NOW_HOUR - 50 * HOUR) for i in range(1, 28801)])
        events, ids = _listed(fake, NOW_HOUR - 48 * HOUR, NOW_HOUR)
        assert len(ids) == 28800
        assert events[-1] == ("checkpoint", NOW_HOUR)
        assert len(fake.calls) < sweep_service.MAX_WINDOW_FETCHES_PER_PASS / 2


class TestABusyHourIsListedWhole:
    @pytest.mark.parametrize("count", [982, 2500])
    def test_every_order_of_the_hour_arrives_once(self, ml, count):
        fake = ml(_busy_hour(count))
        events, ids = _listed(fake, BUSY, BUSY + HOUR)

        assert sorted(ids) == list(range(1, count + 1))
        assert [event[0] for event in events if event[0] != "page"] == ["checkpoint"]
        assert len(fake.calls) < 150

    def test_the_sweep_stores_them_and_finishes_well(self, db, ml):
        ml(_busy_hour(982, created_step=timedelta(minutes=10)))
        result = sweep_service.run_sweep(seller_id=SELLER, window_days=90)

        assert (result.error, result.windows_unenumerable, result.windows_pending) == (None, 0, 0)
        assert db.query(MlOrdersOps).count() == 982
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.last_success_at is not None

    def test_too_many_created_in_the_same_hour_is_reported_not_passed_as_listed(self, ml):
        fake = ml([_order(i, BUSY, BUSY) for i in range(1, 1201)])
        events, _ = _listed(fake, BUSY, BUSY + HOUR)
        assert ("unenumerable", BUSY, BUSY + HOUR) in events

    def test_a_creation_filter_ml_ignores_is_noticed_at_once(self, ml):
        fake = ml(_busy_hour(1200))
        fake.ignores_creation = True
        events, _ = _listed(fake, BUSY, BUSY + HOUR)
        assert ("unenumerable", BUSY, BUSY + HOUR) in events
        assert len(fake.calls) < 10

    def test_an_order_no_creation_part_covers_is_noticed(self, ml):
        orders = _busy_hour(1000)
        orders[0]["date_created"] = (BUSY - timedelta(days=3650)).isoformat()
        events, _ = _listed(ml(orders), BUSY, BUSY + HOUR)
        assert ("unenumerable", BUSY, BUSY + HOUR) in events


class TestAnOrderThatMovesWhileReading:
    def test_the_one_that_took_its_place_is_not_lost(self, ml):
        """Order 1 is updated after the first page: it leaves the hour, the rest move one place back and number 51
        falls between the two pages."""
        fake = ml([_order(i, BUSY, BUSY) for i in range(1, 121)])

        def leave(current: FakeMl) -> None:
            if len(current.calls) == 2:
                current.orders[0] = _order(1, NOW_HOUR, BUSY)

        fake.before_call = leave
        events, ids = _listed(fake, BUSY, BUSY + HOUR)
        assert sorted(ids) == list(range(1, 121))  # 51 included, none handed over twice
        assert events[-1] == ("checkpoint", BUSY + HOUR)

    def test_a_listing_that_stays_short_is_not_passed_as_complete(self, ml, monkeypatch):
        fake = ml([])

        async def short(seller_id, date_from, date_to, offset=0, **created):
            return {"results": [_order(1, BUSY, BUSY)] if offset == 0 else [], "paging": {"total": 60}}

        monkeypatch.setattr(ml_webhook_client, "search_orders", short)
        events, ids = _listed(fake, BUSY, BUSY + HOUR)
        assert ids == [1]
        assert ("unenumerable", BUSY, BUSY + HOUR) in events


class TestASkippedHourIsNotForgotten:
    def test_it_is_kept_apart_the_cursor_goes_on_and_the_pass_is_not_a_success(self, db, ml):
        orders = [_order(i, BUSY, BUSY) for i in range(1, 1201)]
        later = _order(5000, BUSY + 2 * HOUR, BUSY)
        ml([*orders, later])
        result = sweep_service.run_sweep(seller_id=SELLER, window_days=1)

        assert (result.error, result.windows_unenumerable, result.windows_pending) == (None, 1, 1)
        assert db.query(MlOrdersOps).filter_by(order_id=5000).count() == 1
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.window_to is not None and cursor.state == "idle"
        assert cursor.last_success_at is None
        assert "1" in cursor.detail
        [row] = _skipped_rows(db)
        assert sweep_service.tz_aware(row.window_from) == BUSY
        assert sweep_service.tz_aware(row.window_to) == BUSY + HOUR
        assert row.last_success_at is None

    def test_the_next_pass_retries_it_and_closes_it_once_complete(self, db, ml):
        fake = ml([_order(i, BUSY, BUSY) for i in range(1, 1201)])
        sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert sweep_service.tz_aware(cursor.window_to) > BUSY + HOUR

        still = sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        assert (still.windows_unenumerable, still.windows_pending) == (0, 1)
        assert len(_skipped_rows(db)) == 1

        fake.orders = fake.orders[:900]  # ML moved the others to a later hour
        done = sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        assert (done.error, done.windows_pending) == (None, 0)
        assert _skipped_rows(db) == []
        assert db.query(MlOrdersOps).count() == 900
        assert db.query(MlOpsSyncCursor).filter_by(name="sweep").one().last_success_at is not None

    def test_a_failed_retry_keeps_it_and_does_not_stop_the_new_orders(self, db, ml, monkeypatch):
        fake = ml([_order(i, BUSY, BUSY) for i in range(1, 1201)])
        sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        fake.orders.append(_order(7000, NOW_HOUR, NOW_HOUR))

        async def broken_for_that_hour(seller_id, date_from, date_to, offset=0, **created):
            if date_from == BUSY:
                return None
            return await fake.search_orders(seller_id, date_from, date_to, offset, **created)

        monkeypatch.setattr(ml_webhook_client, "search_orders", broken_for_that_hour)
        result = sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        assert (result.error, result.windows_pending) == (None, 1)
        assert db.query(MlOrdersOps).filter_by(order_id=7000).count() == 1
        assert len(_skipped_rows(db)) == 1

    def test_pending_hours_never_take_the_calls_of_the_new_orders(self, db, ml, monkeypatch):
        fake = ml([_order(i, BUSY, BUSY) for i in range(1, 1201)])
        sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        fake.orders.append(_order(7000, NOW_HOUR, NOW_HOUR))
        monkeypatch.setattr(sweep_service, "MAX_WINDOW_FETCHES_PER_PASS", 2)

        result = sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        assert db.query(MlOrdersOps).filter_by(order_id=7000).count() == 1
        assert (result.budget_exhausted, result.windows_pending) == (True, 1)


class TestResumeAfterStoppingEarly:
    def test_the_next_passes_start_from_the_last_complete_hour_and_miss_nothing(self, db, ml, monkeypatch):
        orders = [_order(i, NOW_HOUR - (i % 10 + 1) * HOUR, NOW_HOUR - 20 * HOUR) for i in range(1, 3001)]
        ml(orders)
        monkeypatch.setattr(sweep_service, "MAX_WINDOW_FETCHES_PER_PASS", 40)

        first = sweep_service.run_sweep(seller_id=SELLER, window_days=1)
        assert first.budget_exhausted is True
        assert db.query(MlOpsSyncCursor).filter_by(name="sweep").one().last_success_at is None
        assert db.query(MlOrdersOps).count() < 3000

        for _ in range(5):
            result = sweep_service.run_sweep(seller_id=SELLER, window_days=1)
            if not result.budget_exhausted:
                break
        assert result.budget_exhausted is False
        assert db.query(MlOrdersOps).count() == 3000
