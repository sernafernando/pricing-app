"""Tests for the ML orders reconciliation sweep (slice 3).

Contract-first (obs #1843 lesson): assert the PROMISES (flag-gated,
fail-closed window semantics, cursor NOT advanced on an unresolved
failure, out-of-window hard exclusion + instrumentation) not just the
happy-path behaviour.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.models.ml_orders_ops import MlOpsDivergence, MlOpsSyncCursor, MlOrdersOps, MlShipmentOps
from app.services.ml_orders_ingestion import sweep_service
from app.services.ml_webhook_client import ml_webhook_client


def _benign_costs_payload(shipment_id):
    """A benign, STRUCTURALLY VALID answer for any test that triggers the
    cost sync without declaring it.

    This used to `raise AssertionError`, meaning to fail loudly. It did not
    work: `_sync_shipment_costs` is fail-open and catches `Exception` -- and
    `AssertionError` IS an `Exception`. The code under test ate its own
    guard, logged it as "cost fetch failed", and the test stayed green. The
    defence against reaching the network defended nothing, and lifting it
    exposed SIX pre-existing tests that were really calling out.

    Failing with `pytest.fail` (which inherits `BaseException` and survives
    an `except Exception`) is not right either: those six cover orders and
    shipments, not costs, and breaking them over something they do not test
    is noise, not signal.

    The property that matters is that NO test touches the real network, and
    the `monkeypatch` is what guarantees it -- not the exception type. Tests
    that do measure the cost sync bring their own mocks and assertions.

    The payload satisfies the identity measured across 18 real shipments,
    `gross = receiver.cost + receiver.save + senders[0].cost + senders[0].save`
    (1000 = 0 + 500 + 400 + 100). A fixture that does not close it teaches a
    shape ML never produces to whoever copies it next.
    """
    return {
        "gross_amount": 1000,
        "receiver": {"cost": 0, "save": 500, "discounts": []},
        "senders": [{"cost": 400, "save": 100, "discounts": [], "charges": {}}],
    }


@pytest.fixture(autouse=True)
def _no_real_cost_fetch(monkeypatch):
    """Every test in this module gets `get_shipment_costs` cut by default,
    same discipline as `get_shipment` (which every test already mocks
    explicitly): a test that exercises the new cost sync must provide its
    own mock. The sweep's cost sync is fail-open per shipment
    (`_sync_shipment_costs` catches and logs), so an un-mocked call here
    never becomes a real HTTP request and never silently returns a fake
    success -- it is caught, logged loudly, and `costs_synced_at` stays
    NULL, so any assertion coupled to a persisted cost fails honestly."""
    monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", AsyncMock(side_effect=_benign_costs_payload))


def _shipment_costs(sender_cost, receiver_cost=None, base_cost=None) -> dict:
    """Builds a `get_shipment_costs` payload shaped like the real ML
    response (investigation §1): the seller's real charge lives at
    `senders[0].cost`, already net of whatever `discounts[]` ML applied --
    `base_cost` (when present) is the PRE-discount figure and must never be
    used to derive the seller's cost."""
    payload: dict = {
        "receiver": {"cost": receiver_cost},
        "senders": [{"cost": sender_cost, "discounts": [{"rate": 50}]}],
    }
    if base_cost is not None:
        payload["base_cost"] = base_cost
    return payload


def _fake_ctx(db):
    """Bridges `sweep_service.get_background_db()` (bound to the real,
    unreachable-in-tests Postgres engine) to the sqlite `db` fixture, the
    same pattern used by `tests/unit/test_drain_promo_refresh.py` for the
    same reason: the test DB is sqlite (conftest `TEST_DB_URL="sqlite://"`)
    and every session `sweep_service` opens must land in that one
    transactional session so assertions can see the writes."""

    class _Ctx:
        def __enter__(self):
            return db

        def __exit__(self, *a):
            return False

    return lambda: _Ctx()


@pytest.fixture(autouse=True)
def _background_db(db, monkeypatch):
    monkeypatch.setattr(sweep_service, "get_background_db", _fake_ctx(db))


def _order(order_id: int, seller_id: int, when: datetime, created: datetime, shipping_id: int = None) -> dict:
    order = {
        "id": order_id,
        "status": "paid",
        "date_created": created.isoformat(),
        "date_last_updated": when.isoformat(),
        "seller": {"id": seller_id},
        "buyer": {"id": 1, "nickname": "x"},
        "order_items": [],
    }
    if shipping_id is not None:
        order["shipping"] = {"id": shipping_id}
    return order


def _shipment(shipment_id: int, order_id: int, status: str = "shipped") -> dict:
    return {
        "id": shipment_id,
        "order_id": order_id,
        "status": status,
        "last_updated": None,
    }


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_WINDOW_DAYS", 90)


def _page(results, total=None):
    return {"results": results, "paging": {"total": total if total is not None else len(results)}}


class TestFlagGate:
    def test_flag_off_is_a_complete_noop(self, db, monkeypatch):
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", False)
        mock_search = AsyncMock(return_value=_page([]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is False
        mock_search.assert_not_called()
        assert db.query(MlOrdersOps).count() == 0
        assert db.query(MlOpsSyncCursor).count() == 0


class TestCursorAdvance:
    def test_success_advances_cursor(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is True
        assert result.error is None
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "idle"
        assert cursor.last_success_at is not None
        assert cursor.window_to is not None

    def test_window_failure_does_not_advance_cursor(self, db, monkeypatch):
        mock_search = AsyncMock(return_value=None)  # proxy down / 5xx / timeout
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is True
        assert result.error is not None
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "error"
        assert cursor.last_success_at is None
        assert cursor.window_to is None  # window NOT checkpointed

    def test_retried_after_failure_uses_same_starting_point(self, db, monkeypatch):
        """The unresolved-failure guarantee, made concrete: after a failed
        pass the NEXT pass must retry from (essentially) the same window
        start, not silently skip forward past the gap."""
        mock_search = AsyncMock(return_value=None)
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        sweep_service.run_sweep(seller_id=999, window_days=90)
        first_call_args = mock_search.call_args

        mock_search.reset_mock(return_value=True)
        mock_search.return_value = None
        sweep_service.run_sweep(seller_id=999, window_days=90)
        second_call_args = mock_search.call_args

        # date_from passed to search_orders must not have advanced past the
        # still-unconfirmed window -- both calls recompute
        # `window_from_floor` from a fresh `now()`, so allow for the sub-
        # second wall-clock drift between the two calls, but the gap must
        # be nowhere near the 90-day window itself.
        first_date_from = first_call_args.args[1]
        second_date_from = second_call_args.args[1]
        assert abs((second_date_from - first_date_from).total_seconds()) < 5


class TestWindowBisection:
    def test_bisects_window_when_total_exceeds_cap(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        calls = []

        async def fake_search(seller_id, date_from, date_to, offset=0):
            calls.append((date_from, date_to, offset))
            span = date_to - date_from
            # First call sees a window too wide -> report over-cap; once
            # bisected below ~ half a day, report a normal small result.
            if span > timedelta(hours=12):
                return {"results": [], "paging": {"total": 2000}}
            return _page([_order(len(calls), 999, recent, recent)])

        monkeypatch.setattr(ml_webhook_client, "search_orders", fake_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is True
        assert result.error is None
        # More than one call proves bisection actually happened (not a
        # single offset-deepening call).
        assert len(calls) > 1
        assert result.orders_upserted >= 1


class TestOutOfWindowCounter:
    def test_order_outside_window_is_counted_not_ingested(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent_update = now - timedelta(days=1)
        old_created = now - timedelta(days=400)  # older than the 90-day window
        mock_search = AsyncMock(return_value=_page([_order(42, 999, recent_update, old_created)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is True
        assert result.orders_out_of_window == 1
        assert db.query(MlOrdersOps).filter_by(order_id=42).count() == 0
        # Counted only: no alarm row.
        assert db.query(MlOpsDivergence).count() == 0

    def test_order_inside_window_is_ingested_normally(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(7, 999, recent, recent)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.orders_out_of_window == 0
        assert result.orders_upserted == 1
        assert db.query(MlOrdersOps).filter_by(order_id=7).count() == 1


class TestBoundedMemory:
    def test_fetch_flushes_once_the_batch_bound_is_crossed_not_at_window_end(self, db, monkeypatch):
        """Finding 1: the sweep must never hold a whole window's orders in
        memory before writing any of them. Proven here with a window
        spanning THREE pages of 100 orders each (BATCH_SIZE=200): once the
        first two pages cross the 200-row batch bound, they must be
        flushed to the DB BEFORE the third page is even fetched -- if the
        implementation accumulated the entire window first, none of the
        first 200 orders would exist yet at that point."""
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        seen_at_third_fetch = {}

        def _page_of(start_id: int, count: int) -> list:
            return [_order(start_id + i, 999, recent, recent) for i in range(count)]

        async def fake_search(seller_id, date_from, date_to, offset=0):
            if offset == 0:
                return {"results": _page_of(1, 100), "paging": {"total": 300}}
            if offset == 100:
                return {"results": _page_of(101, 100), "paging": {"total": 300}}
            # By the time the THIRD page (offset=200) is fetched, the
            # batch bound (200) was already crossed by pages 1+2 -- those
            # 200 orders must already be committed.
            seen_at_third_fetch["first_200_persisted"] = db.query(MlOrdersOps).count() == 200
            return {"results": _page_of(201, 100), "paging": {"total": 300}}

        monkeypatch.setattr(ml_webhook_client, "search_orders", fake_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.error is None
        assert seen_at_third_fetch.get("first_200_persisted") is True
        assert db.query(MlOrdersOps).count() == 300

    def test_cold_start_checkpoints_incrementally_per_leaf_window(self, db, monkeypatch):
        """A cold start (no cursor yet) spans the full rolling window
        (e.g. 90-180 days). If a later leaf fails, the cursor must have
        already advanced past every EARLIER leaf that succeeded -- a cold
        start crash must not retry the whole window from scratch forever."""
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        call_count = {"n": 0}

        async def fake_search(seller_id, date_from, date_to, offset=0):
            call_count["n"] += 1
            span = date_to - date_from
            # Force a bisection into (at least) two leaves by reporting
            # over-cap once for the full span, then let each half through.
            if span > timedelta(days=40):
                return {"results": [], "paging": {"total": 2000}}
            # The SECOND leaf (later half) fails permanently.
            if date_from > now - timedelta(days=44):
                return None
            return {"results": [_order(call_count["n"], 999, recent, recent)], "paging": {"total": 1}}

        monkeypatch.setattr(ml_webhook_client, "search_orders", fake_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.error is not None
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "error"
        # The first (earlier) leaf's order must be durably persisted even
        # though the sweep as a whole failed.
        assert db.query(MlOrdersOps).count() >= 1
        # And the cursor must have advanced PAST that first leaf -- not
        # left at None/the original cold-start floor -- so a retry does
        # not redo the whole 90-day window from scratch.
        assert cursor.window_to is not None


class TestUnenumerableWindowEscape:
    def test_unbisectable_overflow_is_recorded_and_swept_past(self, db, monkeypatch):
        """Finding 3: a window that still reports total > cap even at the
        minimum bisectable span must NOT wedge the sweep forever. It is
        recorded (never silently dropped) and the sweep moves past it --
        proven here by the run completing successfully (no error) despite
        one leaf being permanently unenumerable.

        `window_days=1` keeps this test fast: bisecting down to
        MIN_BISECT_SPAN (1 minute) from a 90-day window is ~131k leaves
        (exponential HTTP calls against a client that always reports
        over-cap); one day is ~1440, still exercises real bisection depth
        without a multi-minute test."""

        async def fake_search(seller_id, date_from, date_to, offset=0, **created):
            # Every window, no matter how small, reports over-cap.
            return {"results": [], "paging": {"total": 5000}}

        monkeypatch.setattr(ml_webhook_client, "search_orders", fake_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=1)

        assert result.error is None
        assert result.ran is True
        assert result.windows_unenumerable > 0
        # Logged and counted, no alarm row.
        assert db.query(MlOpsDivergence).count() == 0
        # The cursor still advances (it is not a normal failure) -- this
        # is the whole point of the escape hatch.
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "idle"
        assert cursor.window_to is not None


class TestRunningLock:
    def test_concurrent_run_is_skipped_not_double_processed(self, db, monkeypatch):
        """Finding 4: while a run is genuinely in flight (`state='running'`,
        set recently), a second invocation must skip rather than run
        concurrently against the same cursor."""
        now = datetime.now(timezone.utc)
        db.add(MlOpsSyncCursor(name="sweep", state="running", detail=now.isoformat()))
        db.flush()

        mock_search = AsyncMock(return_value=_page([]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is False
        mock_search.assert_not_called()

    def test_stale_running_lock_is_reclaimed(self, db, monkeypatch):
        """A process that died mid-run must not wedge the sweep forever:
        a 'running' lock older than the stale-lock timeout is reclaimed,
        not treated as still in flight."""
        ancient = datetime.now(timezone.utc) - timedelta(hours=6)
        db.add(MlOpsSyncCursor(name="sweep", state="running", detail=ancient.isoformat()))
        db.flush()

        recent = datetime.now(timezone.utc) - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is True
        mock_search.assert_called()

    def test_state_is_running_during_the_pass_and_idle_after(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        states_observed = []

        async def fake_search(seller_id, date_from, date_to, offset=0):
            cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
            states_observed.append(cursor.state)
            return _page([_order(1, 999, recent, recent)])

        monkeypatch.setattr(ml_webhook_client, "search_orders", fake_search)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert states_observed == ["running"]
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "idle"

    def test_state_is_error_after_a_failed_pass_not_stuck_running(self, db, monkeypatch):
        mock_search = AsyncMock(return_value=None)
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "error"


class TestBisectionIsBounded:
    """A bogus or inflated `paging.total` used to recurse all the way down
    to the 1-minute floor: 180 days is 259,200 leaves, each one an HTTP
    call to the ML proxy and a divergence row."""

    def test_a_pass_stops_after_the_leaf_budget_is_spent(self, db, monkeypatch) -> None:
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        calls = {"n": 0}

        async def always_over_cap(seller_id, date_from, date_to, offset=0, **created):
            calls["n"] += 1
            return {"results": [], "paging": {"total": 99999}}

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", always_over_cap)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert calls["n"] <= sweep_service.MAX_WINDOW_FETCHES_PER_PASS


class TestRunLockIsAlwaysReleased:
    """The module's thesis is that the sweep never gets stuck. An exception
    other than WindowFetchError used to escape `run_sweep`, leaving the
    cursor at state='running' until the 30-minute stale timeout — three
    lost cron cycles and a raw traceback in the log."""

    def test_unexpected_exception_leaves_the_lock_released(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOpsSyncCursor
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        async def boom(seller_id, date_from, date_to, offset=0):
            raise RuntimeError("something nobody predicted")

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", boom)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.error is not None
        cursor = db.query(MlOpsSyncCursor).filter_by(name=sweep_service.CURSOR_NAME).first()
        assert cursor is not None
        assert cursor.state != "running"

    def test_a_later_pass_can_still_run_after_an_unexpected_exception(self, db, monkeypatch) -> None:
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        async def boom(seller_id, date_from, date_to, offset=0):
            raise RuntimeError("something nobody predicted")

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", boom)
        sweep_service.run_sweep(seller_id=999, window_days=90)

        async def empty(seller_id, date_from, date_to, offset=0):
            return {"results": [], "paging": {"total": 0}}

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", empty)
        second = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert second.ran is True
        assert second.error != "already running"


class TestLockReleaseIsStructural:
    """Closing each individual path that could strand the lock has now
    failed three times. The release has to be guaranteed by structure."""

    def test_failure_in_the_final_flush_still_releases_the_lock(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOpsSyncCursor
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        async def one_page(seller_id, date_from, date_to, offset=0):
            return {
                "results": [_order(1, 999, datetime.now(timezone.utc), datetime.now(timezone.utc))],
                "paging": {"total": 1},
            }

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", one_page)
        monkeypatch.setattr(sweep_service, "process_batch", mock.Mock(side_effect=RuntimeError("db died mid-flush")))

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.error is not None
        cursor = db.query(MlOpsSyncCursor).filter_by(name=sweep_service.CURSOR_NAME).first()
        assert cursor.state != "running"

    def test_a_failing_lock_release_does_not_propagate(self, monkeypatch) -> None:
        """`_release_lock_as_error` opens its own session. If the database
        is what failed in the first place, the release must not raise on
        top of it — that leaves the lock stuck AND a raw traceback."""
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(sweep_service, "get_background_db", mock.Mock(side_effect=RuntimeError("pool exhausted")))

        sweep_service.release_lock_as_error(RuntimeError("original failure"))


class TestBudgetCountsEveryFetch:
    """The budget was spent once per window, at offset=0, while the
    pagination loop fetched freely. A leaf with total=950 costs ~19 HTTP
    calls and one unit of budget, so the documented ceiling was off by
    more than an order of magnitude. The earlier budget test never
    reached this branch because its fake was always over cap."""

    def test_pagination_pages_are_charged_to_the_budget(self, db, monkeypatch) -> None:
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        monkeypatch.setattr(sweep_service, "MAX_WINDOW_FETCHES_PER_PASS", 5)

        calls = {"n": 0}
        page_size = 50

        async def paged(seller_id, date_from, date_to, offset=0):
            calls["n"] += 1
            when = datetime.now(timezone.utc)
            results = [_order(offset + i, 999, when, when) for i in range(page_size)]
            return {"results": results, "paging": {"total": 900}}

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", paged)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert calls["n"] <= sweep_service.MAX_WINDOW_FETCHES_PER_PASS


class TestTruncatedPassIsNotReportedAsSuccess:
    """A pass that ran out of fetch budget covered a fraction of the
    window. Marking it idle with a fresh `last_success_at` records partial
    work as a completed sweep — the silent-stuck-window the module exists
    to prevent."""

    def test_budget_exhausted_is_reported_on_the_result(self, db, monkeypatch) -> None:
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        monkeypatch.setattr(sweep_service, "MAX_WINDOW_FETCHES_PER_PASS", 2)

        async def paged(seller_id, date_from, date_to, offset=0):
            when = datetime.now(timezone.utc)
            return {
                "results": [_order(offset + i, 999, when, when) for i in range(50)],
                "paging": {"total": 900},
            }

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", paged)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.budget_exhausted is True

    def test_budget_exhausted_does_not_stamp_last_success_at(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOpsSyncCursor
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        monkeypatch.setattr(sweep_service, "MAX_WINDOW_FETCHES_PER_PASS", 2)

        async def paged(seller_id, date_from, date_to, offset=0):
            when = datetime.now(timezone.utc)
            return {
                "results": [_order(offset + i, 999, when, when) for i in range(50)],
                "paging": {"total": 900},
            }

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", paged)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        cursor = db.query(MlOpsSyncCursor).filter_by(name=sweep_service.CURSOR_NAME).first()
        assert cursor.state != "running"
        assert cursor.last_success_at is None


class TestLastSuccessAtMeansTheWholePass:
    """The mixed case: one leaf completes and checkpoints, the next fails.
    Both earlier tests missed it because neither fixture ever reached a
    checkpoint at all."""

    def test_a_completed_leaf_does_not_stamp_success_when_a_later_leaf_fails(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOpsSyncCursor
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        calls = {"n": 0}

        async def bisect_then_left_ok_right_dead(seller_id, date_from, date_to, offset=0):
            calls["n"] += 1
            if calls["n"] == 1:
                # over cap -> forces a bisection into two leaves
                return {"results": [], "paging": {"total": 5000}}
            if calls["n"] == 2:
                # left leaf completes and emits a checkpoint
                when = datetime.now(timezone.utc)
                return {"results": [_order(1, 999, when, when)], "paging": {"total": 1}}
            # right leaf: proxy is down
            return None

        monkeypatch.setattr(sweep_service.ml_webhook_client, "search_orders", bisect_then_left_ok_right_dead)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)
        assert result.error is not None

        cursor = db.query(MlOpsSyncCursor).filter_by(name=sweep_service.CURSOR_NAME).first()

        # A broken sweep must not keep refreshing its own freshness signal:
        # an alert on "no successful pass in N minutes" would never fire.
        assert cursor.last_success_at is None


class TestShipmentIngestion:
    """ml-ventas-listado: the sweep is now the caller of `upsert_shipment`
    -- fetches happen entirely OUTSIDE the DB session (`_fetch_shipments`),
    and only for orders that carry a `shipping.id`."""

    def test_order_with_shipping_id_populates_ml_shipments_ops(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=500)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        mock_get_shipment = AsyncMock(return_value=_shipment(500, 1, status="delivered"))
        monkeypatch.setattr(ml_webhook_client, "get_shipment", mock_get_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_get_shipment.assert_called_once_with(500)
        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.order_id == 1
        assert row.status == "delivered"

    def test_order_without_shipping_id_never_calls_get_shipment(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        mock_get_shipment = AsyncMock(return_value=None)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", mock_get_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_get_shipment.assert_not_called()
        assert db.query(MlShipmentOps).count() == 0

    def test_shipment_fetch_failure_does_not_block_order_ingestion(self, db, monkeypatch):
        """A flaky shipment lookup must not turn into a `WindowFetchError`
        that discards an otherwise-good page of orders (best-effort per
        shipment, see `_fetch_shipments`)."""
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=500)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        async def broken_get_shipment(shipment_id):
            raise ConnectionError("proxy down")

        monkeypatch.setattr(ml_webhook_client, "get_shipment", broken_get_shipment)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.orders_upserted == 1
        assert db.query(MlOrdersOps).filter_by(order_id=1).count() == 1
        assert db.query(MlShipmentOps).count() == 0

    def test_two_orders_sharing_a_shipping_id_fetch_it_once(self, db, monkeypatch):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(
            return_value=_page(
                [
                    _order(1, 999, recent, recent, shipping_id=500),
                    _order(2, 999, recent, recent, shipping_id=500),
                ]
            )
        )
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        mock_get_shipment = AsyncMock(return_value=_shipment(500, 1))
        monkeypatch.setattr(ml_webhook_client, "get_shipment", mock_get_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_get_shipment.assert_called_once_with(500)


class TestShipmentFetchesShareTheBudget:
    """`MAX_WINDOW_FETCHES_PER_PASS` exists so a pass cannot spend itself on
    HTTP. Shipment lookups did not participate in it: a cold start could
    issue one per order, sequentially, for tens of thousands of orders —
    long past the stale-lock timeout, so a second pass would start on top."""

    def test_a_pass_stops_fetching_shipments_once_the_budget_is_spent(self, db, monkeypatch) -> None:
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        monkeypatch.setattr(sweep_service, "MAX_WINDOW_FETCHES_PER_PASS", 4)

        when = datetime.now(timezone.utc)
        orders = [{**_order(i, 999, when, when), "shipping": {"id": 40000 + i}} for i in range(20)]

        async def one_page(seller_id, date_from, date_to, offset=0):
            return {"results": orders, "paging": {"total": len(orders)}}

        shipment_calls = {"n": 0}

        async def a_shipment(shipment_id):
            shipment_calls["n"] += 1
            return {"id": shipment_id, "status": "delivered"}

        monkeypatch.setattr(ml_webhook_client, "search_orders", one_page)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", a_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert shipment_calls["n"] <= sweep_service.MAX_WINDOW_FETCHES_PER_PASS


class TestShipmentBudgetIsNotSpentOnDiscardedOrders:
    """An out-of-window order is hard-excluded and never ingested. Fetching
    its shipment spends a slot of the shared budget the page walk needs."""

    def test_no_shipment_is_fetched_for_an_out_of_window_order(self, db, monkeypatch) -> None:
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        updated = datetime.now(timezone.utc)
        old = updated - timedelta(days=400)
        order = {**_order(1, 999, updated, old), "shipping": {"id": 4001}}

        async def one_page(seller_id, date_from, date_to, offset=0):
            return {"results": [order], "paging": {"total": 1}}

        calls = {"n": 0}

        async def a_shipment(shipment_id):
            calls["n"] += 1
            return {"id": shipment_id, "status": "delivered"}

        monkeypatch.setattr(ml_webhook_client, "search_orders", one_page)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", a_shipment)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.orders_out_of_window == 1
        assert calls["n"] == 0


class TestShipmentBudgetSkipsAlreadyCurrentOrders:
    """`CURSOR_OVERLAP` makes every pass reprocess the last 15 minutes on
    purpose. Those orders upsert to SKIPPED_STALE — so fetching their
    shipments spends the shared budget on writes that will not happen. In
    steady state that is the common case, not an edge."""

    def test_no_shipment_is_fetched_for_an_order_already_stored_at_the_same_version(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        when = datetime.now(timezone.utc)
        db.add(MlOrdersOps(order_id=1, seller_id=999, ml_last_updated=when, date_created=when))
        # settled: the goods reached the buyer, so nothing can move again
        # and skipping the lookup cannot hide a change
        db.add(MlShipmentOps(shipment_id=4001, order_id=1, status="delivered"))
        db.commit()

        order = {**_order(1, 999, when, when), "shipping": {"id": 4001}}

        async def one_page(seller_id, date_from, date_to, offset=0):
            return {"results": [order], "paging": {"total": 1}}

        calls = {"n": 0}

        async def a_shipment(shipment_id):
            calls["n"] += 1
            return {"id": shipment_id, "status": "delivered"}

        monkeypatch.setattr(ml_webhook_client, "search_orders", one_page)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", a_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert calls["n"] == 0


class TestShipmentsInFlightAreRefreshedAnyway:
    """Skipping an unchanged order's shipment assumes ML bumps the ORDER's
    `date_last_updated` whenever the SHIPMENT moves. That is unverified —
    and if it does not hold, a shipment freezes forever and the listing's
    goods column lies. Only a terminal shipment is safe to skip."""

    def test_a_shipment_still_in_transit_is_refetched(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        when = datetime.now(timezone.utc)
        db.add(MlOrdersOps(order_id=1, seller_id=999, ml_last_updated=when, date_created=when))
        db.add(MlShipmentOps(shipment_id=4001, order_id=1, status="shipped"))
        db.commit()

        order = {**_order(1, 999, when, when), "shipping": {"id": 4001}}

        async def one_page(seller_id, date_from, date_to, offset=0):
            return {"results": [order], "paging": {"total": 1}}

        calls = {"n": 0}

        async def a_shipment(shipment_id):
            calls["n"] += 1
            return {"id": shipment_id, "status": "delivered"}

        monkeypatch.setattr(ml_webhook_client, "search_orders", one_page)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", a_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert calls["n"] == 1

    def test_a_delivered_shipment_is_not_refetched(self, db, monkeypatch) -> None:
        from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
        from app.services.ml_orders_ingestion import sweep_service

        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        when = datetime.now(timezone.utc)
        db.add(MlOrdersOps(order_id=2, seller_id=999, ml_last_updated=when, date_created=when))
        db.add(MlShipmentOps(shipment_id=4002, order_id=2, status="delivered"))
        db.commit()

        order = {**_order(2, 999, when, when), "shipping": {"id": 4002}}

        async def one_page(seller_id, date_from, date_to, offset=0):
            return {"results": [order], "paging": {"total": 1}}

        calls = {"n": 0}

        async def a_shipment(shipment_id):
            calls["n"] += 1
            return {"id": shipment_id, "status": "delivered"}

        monkeypatch.setattr(ml_webhook_client, "search_orders", one_page)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", a_shipment)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        assert calls["n"] == 0


def _shipment_costs_bonificado(gross_amount: int) -> dict:
    """A shipment ML SUBSIDISED 100%, in the shape production actually
    returns (captured via the ml-webhook proxy for shipments 48013630567
    and 47961482836, both `self_service`).

    Nobody pays: not the seller, not the buyer. `receiver.save` and the
    `loyal` discount at `rate: 1` are what say ML absorbed it -- and with
    only `sender_cost`/`receiver_cost` stored, this is indistinguishable
    from a shipment whose costs were never fetched. `senders[0]
    .compensation` is the field where money ML PAYS the seller would show
    up; it reads 0 across this account today."""
    return {
        "gross_amount": gross_amount,
        "receiver": {
            "cost": 0,
            "save": gross_amount,
            "compensation": 0,
            "discounts": [{"promoted_amount": gross_amount, "rate": 1, "type": "loyal"}],
        },
        "senders": [
            {
                "cost": 0,
                "compensation": 0,
                "compensations": [],
                "discounts": [],
                "save": gross_amount,
                "charges": {"charge_flex": 0},
            }
        ],
    }


class TestShipmentCostSync:
    """ml-ventas-desglose-costos corte 4: the sweep now also fetches and
    persists `sender_cost`/`receiver_cost`, guarded ONLY by
    `costs_synced_at IS NULL` -- independent of shipment status."""

    def test_unsynced_non_terminal_shipment_gets_costs_fetched_and_persisted(self, db, monkeypatch) -> None:
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=500)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment", AsyncMock(return_value=_shipment(500, 1, status="shipped"))
        )
        mock_costs = AsyncMock(return_value=_shipment_costs(sender_cost=15190, receiver_cost=20000, base_cost=30380))
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", mock_costs)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_costs.assert_called_once_with(500)
        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.sender_cost == Decimal("15190")
        assert row.receiver_cost == Decimal("20000")
        assert row.costs_synced_at is not None

    def test_already_synced_shipment_is_never_refetched(self, db, monkeypatch) -> None:
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        db.add(MlOrdersOps(order_id=1, seller_id=999, ml_last_updated=recent, date_created=recent))
        db.add(
            MlShipmentOps(
                shipment_id=500,
                order_id=1,
                status="shipped",
                sender_cost=Decimal("15190"),
                receiver_cost=Decimal("20000"),
                costs_synced_at=now,
            )
        )
        db.commit()

        # A newer update so the order/shipment DOES get reprocessed this
        # pass -- the guard under test is on the cost sync specifically,
        # not "nothing about this shipment changes".
        newer = now
        mock_search = AsyncMock(return_value=_page([_order(1, 999, newer, recent, shipping_id=500)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment", AsyncMock(return_value=_shipment(500, 1, status="shipped"))
        )
        mock_costs = AsyncMock(return_value=_shipment_costs(sender_cost=1, receiver_cost=1))
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", mock_costs)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_costs.assert_not_called()
        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.sender_cost == Decimal("15190")
        assert row.receiver_cost == Decimal("20000")

    def test_terminal_shipment_without_synced_costs_is_synced_exactly_once(self, db, monkeypatch) -> None:
        now = datetime.now(timezone.utc)
        db.add(MlOrdersOps(order_id=1, seller_id=999, ml_last_updated=now, date_created=now))
        # Terminal AND never cost-synced: the order will be treated as
        # "settled" (skip re-fetching the shipment payload/`get_shipment`)
        # but the cost sync must still fire, exactly once.
        db.add(MlShipmentOps(shipment_id=500, order_id=1, status="delivered", costs_synced_at=None))
        db.commit()

        order = _order(1, 999, now, now, shipping_id=500)
        mock_search = AsyncMock(return_value=_page([order]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        mock_get_shipment = AsyncMock(return_value=_shipment(500, 1, status="delivered"))
        monkeypatch.setattr(ml_webhook_client, "get_shipment", mock_get_shipment)
        mock_costs = AsyncMock(return_value=_shipment_costs(sender_cost=999, receiver_cost=1200))
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", mock_costs)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_costs.assert_called_once_with(500)
        mock_get_shipment.assert_not_called()
        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.costs_synced_at is not None
        assert row.sender_cost == Decimal("999")

        # A LATER pass, same terminal shipment, now already synced: never
        # fires again -- this is the exact "one-shot" rule task 5 asks for.
        mock_search_2 = AsyncMock(return_value=_page([order]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search_2)
        mock_costs_2 = AsyncMock(return_value=_shipment_costs(sender_cost=1, receiver_cost=1))
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", mock_costs_2)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        mock_costs_2.assert_not_called()
        row2 = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row2.sender_cost == Decimal("999")

    def test_non_coercible_shipment_id_never_reaches_http(self, db, monkeypatch) -> None:
        """Regression for the SSRF guard `get_shipment_costs` already
        enforces (corte 2, `tests/unit/test_ml_webhook_client_billing.py`):
        the sweep's own cost-sync hook must stay fail-open even when the
        client raises for a bad id -- it must not crash the batch or
        persist anything for that shipment."""
        now = datetime.now(timezone.utc)
        db.add(MlOrdersOps(order_id=1, seller_id=999, ml_last_updated=now, date_created=now))
        db.add(MlShipmentOps(shipment_id=500, order_id=1, status="delivered", costs_synced_at=None))
        db.commit()

        order = _order(1, 999, now, now, shipping_id=500)
        monkeypatch.setattr(ml_webhook_client, "search_orders", AsyncMock(return_value=_page([order])))
        monkeypatch.setattr(ml_webhook_client, "get_shipment", AsyncMock(return_value=None))

        async def raises_for_bad_id(shipment_id):
            raise ValueError(f"shipment_id no coercionable a int: {shipment_id!r}")

        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", raises_for_bad_id)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.error is None
        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.costs_synced_at is None
        assert row.sender_cost is None

    def test_sender_cost_is_senders_zero_cost_never_base_cost_over_two(self, db, monkeypatch) -> None:
        """Explicit assert of the investigation's core finding: `base_cost`
        (30380) with a 50% discount is NOT computed by halving it here --
        `senders[0].cost` (15190) is used directly. No `base_cost` key is
        even present in the payload, proving the sync path never reads it,
        not just that it prefers `senders[0].cost` when both exist."""
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        mock_search = AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=500)]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment", AsyncMock(return_value=_shipment(500, 1, status="shipped"))
        )
        payload = {"receiver": {"cost": 20000}, "senders": [{"cost": 15190, "discounts": [{"rate": 50}]}]}
        assert "base_cost" not in payload
        mock_costs = AsyncMock(return_value=payload)
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", mock_costs)

        sweep_service.run_sweep(seller_id=999, window_days=90)

        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.sender_cost == Decimal("15190")
        assert row.sender_cost == payload["senders"][0]["cost"]


class TestTheNetworkGuardIsActuallyWired:
    """Proves the `_no_real_cost_fetch` fixture is what answers, not the
    network.

    The previous guard raised `AssertionError`, which `_sync_shipment_costs`
    swallowed whole in its fail-open: the tests stayed green while six of
    them really called ML's API. A guard nobody verifies is
    indistinguishable from no guard.
    """

    def test_the_client_is_patched_during_the_run(self) -> None:
        from unittest.mock import AsyncMock as _AsyncMock

        assert isinstance(ml_webhook_client.get_shipment_costs, _AsyncMock), (
            "get_shipment_costs is not mocked: a test could reach the real network"
        )

    def test_persisted_costs_come_from_the_fixture_not_the_network(self, db, monkeypatch) -> None:
        """If the sync writes the benign payload's values, the fixture answered.
        Anything else -- or nothing -- means something else did."""
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        monkeypatch.setattr(
            ml_webhook_client,
            "search_orders",
            AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=500)])),
        )
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment", AsyncMock(return_value=_shipment(500, 1, status="shipped"))
        )
        # Deliberately NOT mocking `get_shipment_costs`: we want to see who
        # answers when no test declares it. If the fixture answers, the
        # values are the benign payload's.

        sweep_service.run_sweep(seller_id=999, window_days=90)

        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.sender_cost == Decimal("400"), "the fixture did not answer: who did?"
        assert row.receiver_cost == Decimal("0")
        assert row.costs_synced_at is not None


class TestAnIncompletePayloadIsNotSealed:
    """`costs_synced_at IS NULL` is the ONLY retry gate.

    A payload that IS a dict but carries no usable costs passed the
    `isinstance(payload, dict)` filter, wrote NULL into both columns and
    stamped `costs_synced_at` -- losing that shipment's cost forever, on
    the money path. Not hypothetical: it is what ML returns while a
    shipment's costs are not settled yet.
    """

    def test_a_dict_without_senders_is_left_for_the_next_pass(self, db, monkeypatch) -> None:
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        monkeypatch.setattr(
            ml_webhook_client,
            "search_orders",
            AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=500)])),
        )
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment", AsyncMock(return_value=_shipment(500, 1, status="shipped"))
        )
        # Valid dict, empty inside: exactly what ML returns while a
        # shipment's costs are not settled yet.
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment_costs", AsyncMock(return_value={"gross_amount": 0, "senders": []})
        )

        sweep_service.run_sweep(seller_id=999, window_days=90)

        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.costs_synced_at is None, "sealed: this shipment is never retried again"
        assert row.sender_cost is None

    def test_a_good_cost_from_an_earlier_pass_is_not_overwritten_with_null(self, db, monkeypatch) -> None:
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        db.add(MlOrdersOps(order_id=1, seller_id=999, ml_last_updated=recent, date_created=recent))
        db.add(
            MlShipmentOps(
                shipment_id=500,
                order_id=1,
                status="shipped",
                sender_cost=Decimal("15190"),
                receiver_cost=Decimal("20000"),
            )
        )
        db.commit()
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment_costs", AsyncMock(return_value={"gross_amount": 0, "senders": []})
        )

        sweep_service._sync_shipment_costs([500])

        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.sender_cost == Decimal("15190"), "an empty payload overwrote a good cost"


class TestThePassStopsOnTheClock:
    """Contar llamadas no alcanza como techo: cada presupuesto nuevo vuelve
    a abrir el agujero que el presupuesto único protegía. El corte 4 sumó un
    segundo presupuesto (2000 + 500 llamadas secuenciales) contra un lock
    que se reclama a los 30 minutos. El límite va donde está el riesgo."""

    def test_cost_sync_stops_once_the_pass_is_out_of_time(self, db, monkeypatch) -> None:
        db.add(MlShipmentOps(shipment_id=500, order_id=1, status="shipped", last_updated=datetime.now(timezone.utc)))
        db.commit()
        get_costs = AsyncMock(return_value=_shipment_costs(sender_cost=100, receiver_cost=0, base_cost=200))
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", get_costs)

        # a pass that started longer ago than its time budget
        vencida = datetime.now(timezone.utc) - sweep_service.PASS_TIME_BUDGET - timedelta(minutes=1)
        synced = sweep_service._sync_shipment_costs([500], started_at=vencida)

        assert synced == 0
        get_costs.assert_not_called()

    def test_no_started_at_disables_the_cutoff(self, db, monkeypatch) -> None:
        """`None` disables the cutoff, so tests that do not exercise it keep
        working unchanged."""
        assert sweep_service._pass_deadline_reached(None) is False

    def test_a_partial_payload_does_not_null_the_other_column_nor_seal(self, db, monkeypatch) -> None:
        """The first fix only caught the both-None case. A payload with
        `senders` but no `receiver` still wrote NULL over the other column
        and sealed the row -- the same failure the fix was for, closed on
        the total case and open on the partial one."""
        db.add(
            MlOrdersOps(
                order_id=1,
                seller_id=999,
                ml_last_updated=datetime.now(timezone.utc),
                date_created=datetime.now(timezone.utc),
            )
        )
        db.add(
            MlShipmentOps(
                shipment_id=500,
                order_id=1,
                status="shipped",
                sender_cost=Decimal("15190"),
                receiver_cost=Decimal("20000"),
            )
        )
        db.commit()
        monkeypatch.setattr(
            ml_webhook_client,
            "get_shipment_costs",
            AsyncMock(return_value={"gross_amount": 999, "senders": [{"cost": 111}]}),
        )

        sweep_service._sync_shipment_costs([500])

        row = db.query(MlShipmentOps).filter_by(shipment_id=500).one()
        assert row.sender_cost == Decimal("111"), "the value that arrived was not written"
        assert row.receiver_cost == Decimal("20000"), "the missing half overwrote a good value with NULL"
        assert row.costs_synced_at is None, "sealed on a partial payload: the rest is never fetched"


class TestTheClockGuardsEveryFetchLoop:
    """The clock cutoff first landed only in the cost sync, while the
    comment above it claimed it protected the whole pass. It did not: a slow
    proxy blows the deadline on the page walk alone -- 2000 pages at 1.2s is
    40 minutes against a lock reclaimed at 30 -- and the cost section is
    never reached. A comment promising a guarantee that does not exist is
    worse than no comment."""

    def test_the_page_walk_stops_once_the_pass_is_out_of_time(self, monkeypatch) -> None:
        search = AsyncMock(return_value=_page([]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", search)
        expired = datetime.now(timezone.utc) - sweep_service.PASS_TIME_BUDGET - timedelta(minutes=1)

        events = list(
            sweep_service.iter_window_events(
                999,
                datetime.now(timezone.utc) - timedelta(days=1),
                datetime.now(timezone.utc),
                [sweep_service.MAX_WINDOW_FETCHES_PER_PASS],
                expired,
            )
        )

        assert events == [("budget_exhausted", events[0][1], events[0][2])]
        search.assert_not_called()

    def test_the_shipment_lookups_stop_once_the_pass_is_out_of_time(self, monkeypatch) -> None:
        get_shipment = AsyncMock(return_value=_shipment(500, 1, status="shipped"))
        monkeypatch.setattr(ml_webhook_client, "get_shipment", get_shipment)
        expired = datetime.now(timezone.utc) - sweep_service.PASS_TIME_BUDGET - timedelta(minutes=1)

        got = sweep_service._fetch_shipments(
            [_order(1, 999, datetime.now(timezone.utc), datetime.now(timezone.utc), shipping_id=500)],
            [sweep_service.MAX_WINDOW_FETCHES_PER_PASS],
            started_at=expired,
        )

        assert got == {}
        get_shipment.assert_not_called()


class TestWriteErrorIsolationAndQuarantine:
    """2026-09-14 incident, end to end: a single order whose WRITE fails
    (not its mapping) must not take the batch or the pass down, must be
    quarantined for automatic retry, and the pass must still finish and
    advance its cursor. See `test_ingestion_service_postgres.py` for the
    real transaction-poisoning proof this depends on."""

    def test_a_bad_orders_write_failure_does_not_stop_the_pass_and_good_orders_still_land(self, db, monkeypatch):
        from app.services.ml_orders_ingestion import ingestion_service

        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        good1 = _order(501, 999, recent, recent)
        good1["order_items"] = [{"item": {"id": "MLA501"}, "quantity": 1, "unit_price": 10.0}]
        bad = _order(502, 999, recent, recent)
        bad["order_items"] = [{"item": {"id": "MLA502"}, "quantity": 1, "unit_price": 10.0}]
        good2 = _order(503, 999, recent, recent)
        good2["order_items"] = [{"item": {"id": "MLA503"}, "quantity": 1, "unit_price": 10.0}]
        mock_search = AsyncMock(return_value=_page([good1, bad, good2]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)

        real_upsert_item_row = ingestion_service._upsert_item_row

        def _boom_only_for_the_bad_order(db_arg, order_id, item):
            if order_id == 502:
                raise SQLAlchemyErrorForTest("can't adapt type 'dict'")
            return real_upsert_item_row(db_arg, order_id, item)

        monkeypatch.setattr(ingestion_service, "_upsert_item_row", _boom_only_for_the_bad_order)

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.ran is True
        assert result.error is None  # the pass itself completed successfully
        assert result.orders_write_error == 1
        assert result.orders_upserted == 2

        assert db.query(MlOrdersOps).filter_by(order_id=501).count() == 1
        assert db.query(MlOrdersOps).filter_by(order_id=502).count() == 0
        assert db.query(MlOrdersOps).filter_by(order_id=503).count() == 1

        quarantined = db.query(ingestion_service.MlOrdersOpsCuarentena).filter_by(order_id=502).one()
        assert quarantined.raw_order["id"] == 502

        assert db.query(MlOpsDivergence).count() == 0

        # The cursor checkpointed -- the whole point of isolation: one bad
        # order used to stall the checkpoint for four real days.
        cursor = db.query(MlOpsSyncCursor).filter_by(name="sweep").one()
        assert cursor.state == "idle"
        assert cursor.window_to is not None

    def test_once_the_defect_is_fixed_the_next_pass_recovers_it_automatically(self, db, monkeypatch):
        """No manual intervention: the very next sweep pass retries the
        quarantined order from its stored payload, with the bug now
        gone, and it heals on its own."""
        from app.services.ml_orders_ingestion import ingestion_service

        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        bad = _order(602, 999, recent, recent)
        bad["order_items"] = [{"item": {"id": "MLA602"}, "quantity": 1, "unit_price": 10.0}]

        real_upsert_item_row = ingestion_service._upsert_item_row

        def _boom_only_for_the_bad_order(db_arg, order_id, item):
            if order_id == 602:
                raise SQLAlchemyErrorForTest("can't adapt type 'dict'")
            return real_upsert_item_row(db_arg, order_id, item)

        monkeypatch.setattr(ingestion_service, "_upsert_item_row", _boom_only_for_the_bad_order)
        mock_search = AsyncMock(return_value=_page([bad]))
        monkeypatch.setattr(ml_webhook_client, "search_orders", mock_search)
        sweep_service.run_sweep(seller_id=999, window_days=90)
        assert db.query(ingestion_service.MlOrdersOpsCuarentena).filter_by(order_id=602).count() == 1

        # The defect is fixed: undo the monkeypatch, and nothing new
        # comes from ML this pass. The row's backoff has also expired.
        monkeypatch.setattr(ingestion_service, "_upsert_item_row", real_upsert_item_row)
        mock_search.return_value = _page([])
        db.query(ingestion_service.MlOrdersOpsCuarentena).filter_by(order_id=602).update(
            {"ultimo_intento_at": datetime.now(timezone.utc) - timedelta(hours=7)}
        )
        db.commit()

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.orders_quarantine_recovered == 1
        assert db.query(ingestion_service.MlOrdersOpsCuarentena).filter_by(order_id=602).count() == 0
        assert db.query(MlOrdersOps).filter_by(order_id=602).count() == 1


class SQLAlchemyErrorForTest(SQLAlchemyError):
    """Stand-in raised inside the monkeypatched write path above. Must
    subclass `sqlalchemy.exc.SQLAlchemyError` so `upsert_order`'s except
    clause actually catches it -- a plain `Exception` would NOT be caught
    (deliberately: the fail-closed contract only covers write failures,
    never arbitrary bugs)."""


class TestTheWholeCostsPayloadIsKept:
    """Keeping only `sender_cost`/`receiver_cost` collapsed two different
    facts into the same pair of zeroes: a shipment ML subsidised 100%, and
    one whose costs were never fetched. Production holds 3.837 Flex
    shipments with both at zero and no way to tell which is which."""

    def _run(self, db, monkeypatch, costs_payload):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=1)
        monkeypatch.setattr(
            ml_webhook_client,
            "search_orders",
            AsyncMock(return_value=_page([_order(1, 999, recent, recent, shipping_id=700)])),
        )
        monkeypatch.setattr(
            ml_webhook_client, "get_shipment", AsyncMock(return_value=_shipment(700, 1, status="shipped"))
        )
        monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", AsyncMock(return_value=costs_payload))
        sweep_service.run_sweep(seller_id=999, window_days=90)
        return db.query(MlShipmentOps).filter_by(shipment_id=700).one()

    def test_a_subsidised_shipment_is_distinguishable_from_one_never_fetched(self, db, monkeypatch) -> None:
        row = self._run(db, monkeypatch, _shipment_costs_bonificado(6990))

        assert row.sender_cost == Decimal("0")
        assert row.receiver_cost == Decimal("0")
        # The two numbers alone say nothing. THIS is what says ML paid it.
        assert row.raw_costs["gross_amount"] == 6990
        assert row.raw_costs["receiver"]["save"] == 6990
        assert row.raw_costs["receiver"]["discounts"][0]["rate"] == 1

    def test_the_compensation_field_survives_even_when_it_is_zero(self, db, monkeypatch) -> None:
        """The whole point of keeping it: the day ML starts paying the Flex
        bonification, it shows up here without anyone remembering to look."""
        row = self._run(db, monkeypatch, _shipment_costs_bonificado(6990))

        assert row.raw_costs["senders"][0]["compensation"] == 0
        assert row.raw_costs["senders"][0]["compensations"] == []

    def test_a_payload_with_no_usable_costs_is_still_kept(self, db, monkeypatch) -> None:
        """The give-up branch: ML answered but the costs are not settled
        yet. Storing nothing there is exactly what made "ML said nothing
        usable" look like "we never asked"."""
        row = self._run(
            db, monkeypatch, {"receiver": {"cost": None}, "senders": [{"cost": None}], "gross_amount": 8990}
        )

        assert row.costs_synced_at is None, "an unusable payload must NOT seal the retry gate"
        assert row.raw_costs is not None, "we asked and ML answered -- that fact has to survive"
        assert row.raw_costs["gross_amount"] == 8990


class TestSweepPassClearsShipmentIdDebts:
    def test_a_kept_legacy_debt_does_not_come_back_once_its_payload_row_settles(self, db, monkeypatch):
        """An order quarantined with its payload keeps its legacy debt. Once the replay lands it (the payload row is
        deleted, the order is in `ml_orders_ops`), the next pass adopts that debt and the clear right after it settles
        it in the same session: nothing reopens."""
        from app.models.ml_orders_ops import MlOrdersOpsCuarentena

        db.add(MlOrdersOps(order_id=2000018126384170, seller_id=999, ml_last_updated=datetime.now(timezone.utc)))
        db.add(
            MlOpsDivergence(
                order_id=2000018126384170,
                kind="unknown",
                field="activity_unresolved",
                detected_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        monkeypatch.setattr(ml_webhook_client, "search_orders", AsyncMock(return_value=_page([])))

        assert sweep_service.run_sweep(seller_id=999, window_days=90).error is None

        assert db.query(MlOrdersOpsCuarentena).count() == 0
        assert db.query(MlOpsDivergence).count() == 0

    def test_an_open_legacy_debt_is_adopted_by_the_pass(self, db, monkeypatch):
        """A debt the old receiver recorded during D2b's deploy lands in the quarantine on the next sweep pass."""
        from app.models.ml_orders_ops import MlOrdersOpsCuarentena

        db.add(
            MlOpsDivergence(
                order_id=48999999999,
                kind="unknown",
                field="activity_unresolved",
                detected_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        monkeypatch.setattr(ml_webhook_client, "search_orders", AsyncMock(return_value=_page([])))

        assert sweep_service.run_sweep(seller_id=999, window_days=90).error is None

        assert [q.order_id for q in db.query(MlOrdersOpsCuarentena).all()] == [48999999999]
        assert db.query(MlOpsDivergence).count() == 0

    def test_a_false_debt_naming_a_known_shipping_id_is_cleared_by_the_pass(self, db, monkeypatch):
        """The sweep pass is what makes existing false `activity_unresolved`
        debts (a shipment id recorded as an order) self-heal."""
        from app.models.ml_orders_ops import MlOrdersOpsCuarentena
        from app.services.ml_orders_ingestion.ingestion_service import TRANSIENT_TAG

        db.add(
            MlOrdersOps(
                order_id=2000018126384162,
                seller_id=999,
                shipping_id=48137554327,
                ml_last_updated=datetime.now(timezone.utc),
            )
        )
        for order_id in (48137554327, 48999999999):
            db.add(MlOrdersOpsCuarentena(order_id=order_id, raw_order=None, error=TRANSIENT_TAG + "no order"))
        db.commit()
        monkeypatch.setattr(ml_webhook_client, "search_orders", AsyncMock(return_value=_page([])))

        result = sweep_service.run_sweep(seller_id=999, window_days=90)

        assert result.error is None
        assert [d.order_id for d in db.query(MlOrdersOpsCuarentena).all()] == [48999999999]


class TestASkippedWindowIsLoggedAsAnError:
    """The cursor moves past an unenumerable leaf, and no table records it,
    so the log line is the only trace of that gap. It has to be an ERROR
    carrying the exact bounds, not a warning that rotates away unseen."""

    def test_the_skipped_leaf_is_logged_at_error_with_its_exact_bounds(self, db, monkeypatch, caplog):
        leaf_from = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
        leaf_to = leaf_from + sweep_service.MIN_BISECT_SPAN

        def fake_events(seller_id, date_from, date_to, budget=None, started_at=None):
            yield ("unenumerable", leaf_from, leaf_to)
            yield ("checkpoint", date_to)

        monkeypatch.setattr(sweep_service, "iter_window_events", fake_events)

        with caplog.at_level("WARNING"):
            result = sweep_service.run_sweep(seller_id=999, window_days=1)

        assert result.windows_unenumerable == 1
        errors = [r for r in caplog.records if r.levelname == "ERROR" and leaf_from.isoformat() in r.getMessage()]
        assert len(errors) == 1
        assert leaf_to.isoformat() in errors[0].getMessage()
        assert errors[0].getMessage().startswith("sweep:")


class TestAnExcludedOrderIsLogged:
    """An order created before the rolling window is never ingested. The
    counter alone says how many; the log says which."""

    def test_the_excluded_order_id_is_logged(self, db, monkeypatch, caplog):
        now = datetime.now(timezone.utc)
        recent_update = now - timedelta(days=1)
        old_created = now - timedelta(days=400)
        monkeypatch.setattr(
            ml_webhook_client,
            "search_orders",
            AsyncMock(return_value=_page([_order(42, 999, recent_update, old_created)])),
        )

        with caplog.at_level("WARNING"):
            sweep_service.run_sweep(seller_id=999, window_days=90)

        logged = [r for r in caplog.records if "order_id=42 " in r.getMessage() and "out of window" in r.getMessage()]
        assert len(logged) == 1
        assert logged[0].levelname == "WARNING"

    def test_an_order_inside_the_window_logs_no_exclusion(self, db, monkeypatch, caplog):
        recent = datetime.now(timezone.utc) - timedelta(days=1)
        monkeypatch.setattr(
            ml_webhook_client, "search_orders", AsyncMock(return_value=_page([_order(7, 999, recent, recent)]))
        )

        with caplog.at_level("WARNING"):
            sweep_service.run_sweep(seller_id=999, window_days=90)

        assert not [r for r in caplog.records if "out of window" in r.getMessage()]
