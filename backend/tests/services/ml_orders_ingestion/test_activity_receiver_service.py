"""Tests for the event-driven activity drain
(ml-activity-receiver, slice 3 of 4).

Contract-first (same discipline as `test_sweep_service.py` /
`test_backfill_payments_costs_service.py`): assert the PROMISES this
slice exists to prove --
  1. `activity_cursor` advances only after `process_batch`'s write
     session has committed.
  2. A truncated page walk is not stamped complete.
  3. HTTP 400 (`ActivityCursorRejected`) is visible (error state), never
     a silent reset of the cursor.
  4. `orders_unresolved` (genuinely failed) stays distinct from
     `orders_not_attempted` (the budget never reached it) -- the same
     bug class fixed in commit `9cc60ef7`.
Plus: flag-off is a complete no-op with `error=None`, and re-processing
an already-ingested order (cursor moved twice over the same order) is a
true no-op.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import JSON

from app.core import shutdown
from app.core.config import settings
from app.models.ml_orders_ops import (
    MlOpsDivergence,
    MlOpsSyncCursor,
    MlOrdersOps,
    MlOrdersOpsCuarentena,
    MlShipmentOps,
)
from app.services.ml_orders_ingestion import activity_receiver_service as service
from app.services.ml_orders_ingestion import ingestion_service, shipment_refresh, sweep_service
from app.services.ml_webhook_client import ActivityCursorRejected, ml_webhook_client


def _quarantined_miss(order_id: int) -> MlOrdersOpsCuarentena:
    """An `activity_unresolved` debt: a quarantine row with no payload (ML never gave the order back)."""
    return MlOrdersOpsCuarentena(
        order_id=order_id, raw_order=None, error=ingestion_service.TRANSIENT_TAG + "get_order returned nothing"
    )


def _quarantined_write_error(order_id: int) -> MlOrdersOpsCuarentena:
    """A write that failed: the row keeps ML's payload, and only the replay may settle it."""
    return MlOrdersOpsCuarentena(
        order_id=order_id, raw_order={"id": order_id}, error=ingestion_service.PERMANENT_TAG + "boom"
    )


def _unresolved(db) -> list:
    return (
        db.query(MlOrdersOpsCuarentena)
        .filter(MlOrdersOpsCuarentena.raw_order.is_(None))
        .order_by(MlOrdersOpsCuarentena.order_id)
        .all()
    )


def _fake_ctx(db):
    class _Ctx:
        def __enter__(self):
            return db

        def __exit__(self, *a):
            return False

    return lambda: _Ctx()


@pytest.fixture(autouse=True)
def _background_db(db, monkeypatch):
    # `process_batch` is reused straight from `sweep_service`, which opens
    # ITS OWN `get_background_db()` -- both module bindings must land in
    # the same sqlite test session, same discipline as the backfill's own
    # test module.
    monkeypatch.setattr(service, "get_background_db", _fake_ctx(db))
    monkeypatch.setattr(sweep_service, "get_background_db", _fake_ctx(db))
    monkeypatch.setattr(shipment_refresh, "get_background_db", _fake_ctx(db))


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
    monkeypatch.setattr(settings, "ML_ORDERS_OPS_WINDOW_DAYS", 90)


@pytest.fixture(autouse=True)
def _no_real_cost_fetch(monkeypatch):
    """`process_batch` calls into shipment/cost/payment sync for any
    order carrying a `shipping_id` -- none of the orders built by
    `_order()` below carry one, so this is a defensive net (matches
    `test_sweep_service.py`'s own default) rather than something these
    tests rely on."""
    monkeypatch.setattr(ml_webhook_client, "get_shipment_costs", AsyncMock(return_value=None))
    monkeypatch.setattr(ml_webhook_client, "get_shipment", AsyncMock(return_value=None))
    monkeypatch.setattr(ml_webhook_client, "get_payment", AsyncMock(return_value=None))


def _order(order_id: int, seller_id: int = 999, when: datetime = None, created: datetime = None) -> dict:
    """The shape `/orders/<id>` ACTUALLY returns, which is what the drain
    calls -- note `last_updated`, NOT `date_last_updated`.

    This fixture used to invent `date_last_updated`, the shape of
    `/orders/search` (what the sweep calls). That single wrong key made
    every test here pass against a payload ML never sends, while in
    production every resolved order failed to map and nothing was
    ingested for a week. Verified live on 2026-09-10 against order
    2000018378699734: the single-order endpoint has no
    `date_last_updated` key at all.
    """
    when = when or (datetime.now(timezone.utc) - timedelta(days=1))
    created = created or when
    return {
        "id": order_id,
        "status": "paid",
        "date_created": created.isoformat(),
        "last_updated": when.isoformat(),
        "seller": {"id": seller_id},
        "buyer": {"id": 1, "nickname": "x"},
        "order_items": [],
    }


def _event(order_id: int, topic: str = "orders_v2") -> dict:
    return {
        "topic": topic,
        "order_id": order_id,
        "pack_id": None,
        "resource": f"/orders/{order_id}",
        "sent": datetime.now(timezone.utc).isoformat(),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def _shipment_event(shipment_id: int) -> dict:
    """Real production shape (bridge `webhooks` table): the `order_id` field
    carries the SHIPMENT id; only `resource` says what it is."""
    return {
        "topic": "shipments",
        "order_id": shipment_id,
        "pack_id": None,
        "resource": f"/shipments/{shipment_id}",
        "sent": datetime.now(timezone.utc).isoformat(),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def _flex_event(shipment_id: int) -> dict:
    return {
        "topic": "flex-handshakes",
        "order_id": shipment_id,
        "pack_id": None,
        "resource": f"/flex/sites/MLA/shipments/{shipment_id}/assignment/v1",
        "sent": datetime.now(timezone.utc).isoformat(),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def _other_event(topic: str, resource: str, order_id: int) -> dict:
    return {
        "topic": topic,
        "order_id": order_id,
        "pack_id": None,
        "resource": resource,
        "sent": datetime.now(timezone.utc).isoformat(),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def _page(events, has_more=False, next_cursor="cursor-2"):
    return {"events": events, "has_more": has_more, "next_cursor": next_cursor}


class TestFlagGate:
    def test_flag_off_is_a_complete_noop(self, db, monkeypatch):
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", False)
        mock_activity = AsyncMock(return_value=_page([]))
        mock_get_order = AsyncMock(return_value=_order(1))
        monkeypatch.setattr(ml_webhook_client, "get_activity", mock_activity)
        monkeypatch.setattr(ml_webhook_client, "get_order", mock_get_order)

        result = service.drain_activity()

        assert result.ran is False
        assert result.error is None
        mock_activity.assert_not_called()
        mock_get_order.assert_not_called()
        assert db.query(MlOrdersOps).count() == 0
        assert db.query(MlOpsSyncCursor).count() == 0

    def test_flag_off_mutation_verified(self, db, monkeypatch):
        """Mutation-verify the guard actually gates the HTTP/DB work: with
        the flag forced back on (simulating the guard being broken/
        bypassed), the exact same setup DOES call `get_activity` -- proving
        the `assert_not_called()` above is a real check, not a tautology
        that would pass even if the guard did nothing."""
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", False)
        mock_activity = AsyncMock(return_value=_page([]))
        monkeypatch.setattr(ml_webhook_client, "get_activity", mock_activity)
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=None))

        # With the flag forced True (the mutated/bypassed-guard scenario),
        # the drain DOES proceed and DOES call get_activity.
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        service.drain_activity()
        mock_activity.assert_called_once()

        # Restored to the real, tested state: flag off never calls it.
        mock_activity.reset_mock()
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", False)
        # Fresh lock (the prior run above claimed and released it).
        result = service.drain_activity()
        assert result.ran is False
        mock_activity.assert_not_called()


class TestCursorAdvancesOnlyAfterCommit:
    def test_success_advances_cursor(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        result = service.drain_activity()

        assert result.ran is True
        assert result.error is None
        assert db.query(MlOrdersOps).filter_by(order_id=1).count() == 1
        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert cursor.state == "idle"
        assert cursor.activity_cursor == "c1"

    def test_ingestion_failure_mid_page_does_not_advance_cursor(self, db, monkeypatch):
        """Mutation: force `process_batch` to raise mid-page (simulating a
        write failure) and confirm `activity_cursor` did NOT move -- the
        same events must be re-delivered next run."""
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "process_batch", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))

        result = service.drain_activity()

        assert result.ran is True
        assert result.error is not None
        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert cursor.state == "error"
        assert cursor.activity_cursor is None  # never advanced
        assert db.query(MlOrdersOps).count() == 0


class TestTruncatedPageNotStampedComplete:
    def test_order_budget_exhausted_mid_page_leaves_pass_incomplete(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=True, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)

        result = service.drain_activity()

        assert result.ran is True
        assert result.orders_resolved == 1
        assert result.orders_not_attempted == 1
        assert result.budget_exhausted is True

        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert cursor.state == "idle"
        assert cursor.last_success_at is None  # NOT stamped complete
        assert cursor.activity_cursor is None  # this page never advanced past

    def test_mutation_hardcoding_complete_true_would_fail(self, db, monkeypatch):
        """Mutation-verify: temporarily force `release_lock_as_idle` to
        always be called with `complete=True` and confirm the assertion
        above would fail (proving it is a real check, not a tautology)."""
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=True, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)

        original_release = service.release_lock_as_idle

        def _forced_complete(now, complete=True, cursor_name=service.CURSOR_NAME):
            return original_release(now, complete=True, cursor_name=cursor_name)

        monkeypatch.setattr(service, "release_lock_as_idle", _forced_complete)

        service.drain_activity()

        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        # With the mutation, last_success_at WOULD be set -- proving the
        # real code path (asserted in the test above) actually depends on
        # `complete=False` being passed for real.
        assert cursor.last_success_at is not None


class TestInvalidCursorIsVisibleNeverSilentReset:
    def test_http_400_marks_error_state_and_leaves_cursor_untouched(self, db, monkeypatch):
        cursor = MlOpsSyncCursor(name="ml_activity", state="idle", activity_cursor="known-good")
        db.add(cursor)
        db.flush()

        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(side_effect=ActivityCursorRejected("cursor invalido")),
        )
        get_order_mock = AsyncMock(return_value=_order(1))
        monkeypatch.setattr(ml_webhook_client, "get_order", get_order_mock)

        result = service.drain_activity()

        assert result.ran is True
        assert result.error is not None

        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert cursor.state == "error"
        assert cursor.activity_cursor == "known-good"  # byte-identical, never reset
        get_order_mock.assert_not_called()


class TestUnresolvedVsNotAttemptedDistinction:
    def test_budget_exhaustion_keeps_the_two_counters_distinct(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2), _event(3)], has_more=True, next_cursor="c1")),
        )

        def _get_order(order_id):
            if order_id == 1:
                return _order(1)
            return None  # order 2 genuinely fails to resolve

        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(side_effect=_get_order))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 2)

        result = service.drain_activity()

        assert result.orders_resolved == 1
        assert result.orders_unresolved == 1  # order 2: attempted, ML said no
        assert result.orders_not_attempted == 1  # order 3: budget never reached it


class TestDedupPerPassNotPerPage:
    def test_same_order_id_across_two_pages_fetched_once(self, db, monkeypatch):
        page1 = _page([_event(1), _event(1)], has_more=True, next_cursor="c1")
        page2 = _page([_event(1)], has_more=False, next_cursor="c2")
        monkeypatch.setattr(ml_webhook_client, "get_activity", AsyncMock(side_effect=[page1, page2]))
        get_order_mock = AsyncMock(return_value=_order(1))
        monkeypatch.setattr(ml_webhook_client, "get_order", get_order_mock)

        result = service.drain_activity()

        assert result.ran is True
        assert result.error is None
        get_order_mock.assert_called_once_with(1)
        assert result.orders_resolved == 1


class TestIdempotentReDelivery:
    def test_reprocessing_same_order_is_a_noop(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        first = service.drain_activity()
        assert first.ran is True
        assert db.query(MlOrdersOps).filter_by(order_id=1).count() == 1

        # A second drain "delivers" the same event again (e.g. the cursor
        # advance committed but the ping caller retried) with an
        # unchanged payload.
        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        cursor.state = "idle"
        db.flush()

        second = service.drain_activity()

        assert second.ran is True
        assert second.error is None
        assert db.query(MlOrdersOps).filter_by(order_id=1).count() == 1  # no duplicate row


class TestConcurrentPing:
    def test_second_drain_while_locked_is_a_noop(self, db, monkeypatch):
        cursor = MlOpsSyncCursor(name="ml_activity", state="running", detail=datetime.now(timezone.utc).isoformat())
        db.add(cursor)
        db.flush()

        mock_activity = AsyncMock(return_value=_page([]))
        monkeypatch.setattr(ml_webhook_client, "get_activity", mock_activity)

        result = service.drain_activity()

        assert result.ran is False
        assert result.error == "already running"
        mock_activity.assert_not_called()


class TestUnusableNextCursorIsNeverPersisted:
    """A page whose `next_cursor` is missing or null must not reach
    `activity_cursor`. Persisting NULL there IS the silent reset back to
    "never drained" that this module promises is impossible -- the next
    run would re-drain the entire feed from zero. With `has_more` still
    true it is also an infinite walk: `since` returns to the start, the
    per-pass dedup suppresses every `get_order`, and the loop spins
    against the bridge until the pass deadline."""

    # Capped on purpose, everywhere in this class. Without the guard the
    # drain genuinely spins -- `since` goes back to the start, the
    # per-pass dedup suppresses every `get_order`, and nothing consumes
    # budget -- so it would only stop at `PASS_TIME_BUDGET`, roughly 25
    # minutes. A regression has to fail these tests in seconds instead of
    # hanging CI, so the mock runs out of pages and raises.
    _MAX_PAGES_BEFORE_GIVING_UP = 3

    def _drain_with_cursor(self, db, monkeypatch, next_cursor, has_more):
        cursor = MlOpsSyncCursor(name="ml_activity", state="idle", activity_cursor="known-good")
        db.add(cursor)
        db.flush()
        page = _page([_event(1)], has_more=has_more, next_cursor=next_cursor)
        activity = AsyncMock(
            side_effect=[page] * self._MAX_PAGES_BEFORE_GIVING_UP + [RuntimeError("walked past an unusable cursor")]
        )
        monkeypatch.setattr(ml_webhook_client, "get_activity", activity)
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        return service.drain_activity(), activity

    @pytest.mark.parametrize("next_cursor", [None, ""])
    def test_the_stored_cursor_is_left_untouched(self, db, monkeypatch, next_cursor):
        self._drain_with_cursor(db, monkeypatch, next_cursor, has_more=True)

        stored = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert stored.activity_cursor == "known-good"

    def test_the_pass_is_not_stamped_complete(self, db, monkeypatch):
        self._drain_with_cursor(db, monkeypatch, None, has_more=True)

        stored = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert stored.last_success_at is None

    def test_it_stops_instead_of_walking_forever(self, db, monkeypatch):
        """`has_more=True` with no usable cursor is the infinite-loop
        shape: the bridge must be asked exactly once, not repeatedly.

        The mock is capped on purpose. Without the guard the drain really
        does spin -- `since` returns to the start, the per-pass dedup
        suppresses every `get_order`, and nothing consumes budget -- so it
        would only stop at `PASS_TIME_BUDGET`, roughly 25 minutes. A
        regression must fail this test in seconds, not hang CI, so the
        fourth call raises instead of returning another page.
        """
        _, activity = self._drain_with_cursor(db, monkeypatch, None, has_more=True)

        assert activity.await_count == 1


class TestAnUnresolvedOrderLeavesVisibleDebt:
    """`get_order` returning None covers timeouts, network errors and 5xx
    -- transient answers, not ML's final word. Once the cursor moves past
    that page the event never comes back, so the miss must survive as an
    operator-facing row instead of a number that dies with the request.

    The cursor still advances on purpose: refusing to advance while any
    order is unresolved wedges the whole feed behind a single permanently
    dead order, which is the bug fixed in `9cc60ef7` for the payments
    backfill. The debt is recorded and the audit sweep re-ingests it.
    """

    def _unresolved_rows(self, db):
        return _unresolved(db)

    def test_a_miss_is_recorded_against_its_own_order(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=False, next_cursor="c1")),
        )

        def _get_order(order_id):
            return _order(1) if order_id == 1 else None

        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(side_effect=_get_order))

        service.drain_activity()

        rows = self._unresolved_rows(db)
        assert [r.order_id for r in rows] == [2]

    def test_a_new_miss_is_logged_once_with_its_order_id(self, db, monkeypatch, caplog):
        """No screen reads the debt row, so the first miss of an order is
        logged with its id; a repeated miss of the same order only
        refreshes the row and does not log again."""
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=None))

        with caplog.at_level("WARNING"):
            for cursor in ("c1", "c2"):
                monkeypatch.setattr(
                    ml_webhook_client,
                    "get_activity",
                    AsyncMock(return_value=_page([_event(2)], has_more=False, next_cursor=cursor)),
                )
                service.drain_activity()

        logged = [r for r in caplog.records if "order_id=2 " in r.getMessage() and "unresolved" in r.getMessage()]
        assert len(logged) == 1
        assert logged[0].levelname == "WARNING"

    def test_the_cursor_still_advances_so_one_dead_order_cannot_wedge_the_feed(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(2)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=None))

        service.drain_activity()

        stored = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert stored.activity_cursor == "c1"

    def test_resolving_later_clears_the_debt(self, db, monkeypatch):
        """A settled debt must not linger as a permanent false alarm --
        the same lesson as clearing the cost-sync give-up counter on
        success."""
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(2)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=None))
        service.drain_activity()
        assert len(self._unresolved_rows(db)) == 1

        # Second pass: the same order now resolves.
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(2)], has_more=False, next_cursor="c2")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(2)))
        service.drain_activity()

        assert self._unresolved_rows(db) == []


class TestTheMissLivesInTheQuarantine:
    """remove-ml-divergences D2b (owner: "divergencias no debería ni existir"): an order ML did not give back is a
    quarantine row with no payload, retried like every other quarantined order; `ml_ops_divergence` is not written."""

    def _drain_a_miss(self, monkeypatch, order_id=2):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(order_id)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=None))
        assert service.drain_activity().error is None

    def test_a_miss_is_a_transient_quarantine_row_without_payload(self, db, monkeypatch):
        self._drain_a_miss(monkeypatch)

        [row] = _unresolved(db)
        assert row.order_id == 2
        assert row.raw_order is None
        assert row.error.startswith(ingestion_service.TRANSIENT_TAG)
        assert row.intentos == 1
        assert db.query(MlOpsDivergence).count() == 0

    def test_a_miss_keeps_a_quarantined_payload(self, db, monkeypatch):
        db.add(_quarantined_write_error(2))
        db.commit()

        self._drain_a_miss(monkeypatch)

        row = db.get(MlOrdersOpsCuarentena, 2)
        db.refresh(row)
        assert row.raw_order == {"id": 2}
        assert row.error == ingestion_service.PERMANENT_TAG + "boom"
        assert row.intentos == 1

    def test_resolving_later_keeps_a_quarantined_payload(self, db, monkeypatch):
        db.add(_quarantined_write_error(1))
        db.commit()

        service._clear_unresolved_orders(db, [1])
        db.commit()

        assert db.get(MlOrdersOpsCuarentena, 1).raw_order == {"id": 1}

    def test_a_json_null_payload_is_no_payload(self, db):
        """Mixed-version deploy window: the old replay re-quarantines a copied row through a JSONB column without
        `none_as_null`, storing the JSON `null` literal. It is still a debt: the replay skips it and it is settled
        once its order lands."""
        db.execute(
            MlOrdersOpsCuarentena.__table__.insert().values(
                order_id=6, raw_order=JSON.NULL, error=ingestion_service.PERMANENT_TAG + "mapping error on retry"
            )
        )
        db.execute(
            MlOrdersOpsCuarentena.__table__.update()
            .where(MlOrdersOpsCuarentena.order_id == 6)
            .values(ultimo_intento_at=datetime.now(timezone.utc) - timedelta(days=1))
        )
        db.commit()

        assert ingestion_service.retry_quarantined_orders(db).attempted == 0
        db.add(MlOrdersOps(order_id=6, seller_id=999, ml_last_updated=datetime.now(timezone.utc)))
        db.commit()
        assert service._clear_resolved_unresolved_debts(db) == 1

    def test_the_replay_skips_a_row_without_payload(self, db):
        miss = _quarantined_miss(5)
        miss.ultimo_intento_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.add(miss)
        db.commit()

        result = ingestion_service.retry_quarantined_orders(db)
        db.commit()

        assert result.attempted == 0
        [row] = _unresolved(db)
        assert (row.order_id, row.intentos) == (5, 1)


class TestAdoptLegacyDebts:
    """D2b's migration moves the open debts out of `ml_ops_divergence`. Until the receiver restarts on the new code
    it still records new ones there, after the copy ran; the sweep pass adopts every open one left, so none is lost."""

    def _legacy(self, db, order_id, state="open", field="activity_unresolved", detected_at=None):
        db.add(
            MlOpsDivergence(
                order_id=order_id,
                kind="unknown",
                field=field,
                state=state,
                detected_at=detected_at or datetime.now(timezone.utc),
            )
        )

    def test_an_open_legacy_debt_moves_to_the_quarantine(self, db):
        detected = datetime(2026, 10, 27, 23, 0, tzinfo=timezone.utc)
        self._legacy(db, 40, detected_at=detected)
        self._legacy(db, 41, state="acknowledged")
        self._legacy(db, 42, state="ignored")
        self._legacy(db, 43)
        db.add(_quarantined_write_error(43))
        self._legacy(db, 0, field="cost_sync:700")
        self._legacy(db, 44, field="other_field")
        db.commit()

        moved = service._adopt_legacy_unresolved_debts(db)
        db.commit()

        assert moved == 2
        assert [row.order_id for row in _unresolved(db)] == [40, 41]
        adopted = db.get(MlOrdersOpsCuarentena, 40)
        assert adopted.error == service.UNRESOLVED_ERROR
        assert adopted.primera_falla_at.replace(tzinfo=timezone.utc) == detected
        # A quarantined payload wins, and the legacy debt of that order stays (a downgrade keeps it).
        assert db.get(MlOrdersOpsCuarentena, 43).raw_order == {"id": 43}
        left = sorted((d.order_id, d.field, d.state) for d in db.query(MlOpsDivergence).all())
        assert left == [
            (0, "cost_sync:700", "open"),
            (42, "activity_unresolved", "ignored"),
            (43, "activity_unresolved", "open"),
            (44, "other_field", "open"),
        ]

    def test_a_debt_recorded_after_the_copy_is_not_deleted(self, db, monkeypatch):
        """Postgres READ COMMITTED: a debt the old receiver commits between the copy and the delete is not in the
        copy's snapshot. The delete takes only the debts the quarantine now holds, so this one waits for the next
        pass instead of vanishing."""
        self._legacy(db, 40)
        db.commit()
        execute = db.execute

        def execute_then_record_a_debt(statement, *args, **kwargs):
            result = execute(statement, *args, **kwargs)
            if getattr(statement, "is_insert", False):
                self._legacy(db, 45)
                db.flush()
            return result

        monkeypatch.setattr(db, "execute", execute_then_record_a_debt)

        assert service._adopt_legacy_unresolved_debts(db) == 1
        db.commit()

        assert [row.order_id for row in _unresolved(db)] == [40]
        assert [d.order_id for d in db.query(MlOpsDivergence).all()] == [45]

    def test_running_it_twice_is_a_no_op_the_second_time(self, db):
        self._legacy(db, 40)
        db.commit()

        first = service._adopt_legacy_unresolved_debts(db)
        db.commit()
        second = service._adopt_legacy_unresolved_debts(db)

        assert (first, second) == (1, 0)


class TestColdStart:
    """The very first run has `activity_cursor = NULL`. Verified live
    against the bridge on 2026-09-09: `?since=` (empty) answers HTTP 200
    and starts from the beginning of the feed, so a cold start is a
    normal drain, not an `ActivityCursorRejected` that would park the
    receiver in `state='error'` before it ever ran."""

    def test_a_null_cursor_drains_normally_and_stores_the_first_cursor(self, db, monkeypatch):
        activity = AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="first"))
        monkeypatch.setattr(ml_webhook_client, "get_activity", activity)
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        result = service.drain_activity()

        assert result.error is None
        assert activity.await_args.kwargs["since"] is None
        stored = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert stored.activity_cursor == "first"


class TestAResolvedOrderIsActuallyWritten:
    """The drain used to count `orders_resolved` -- ML answered -- and
    throw away what `process_batch` did next. A field-name mismatch made
    every resolved order fail to map, and the pass still reported
    "resolved=N" with nothing ingested. Resolution is the HTTP half; the
    result has to carry the writing half too."""

    def test_an_order_off_the_real_endpoint_is_upserted(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        result = service.drain_activity()

        assert result.orders_resolved == 1
        assert result.orders_upserted == 1
        assert result.orders_mapping_error == 0
        assert db.query(MlOrdersOps).filter_by(order_id=1).one_or_none() is not None

    def test_a_payload_that_cannot_map_is_counted_not_swallowed(self, db, monkeypatch):
        """The failure that actually happened: resolved, then dropped. It
        must show up as a mapping error rather than vanishing."""
        broken = _order(1)
        del broken["last_updated"]
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=broken))

        result = service.drain_activity()

        assert result.orders_resolved == 1
        assert result.orders_upserted == 0
        assert result.orders_mapping_error == 1
        assert db.query(MlOrdersOps).filter_by(order_id=1).one_or_none() is None


class TestAPageAlwaysFitsInsideAPass:
    """The stall that happened in production on 2026-09-11.

    Two rules, each correct: a page that could not be fully handled does
    NOT advance the cursor (so nothing is skipped), and a pass stops when
    its order budget or its deadline runs out. Together, a page as large
    as the budget wedges the feed -- the next pass re-asks the same page,
    runs short in the same place, and the cursor never moves. Drains
    chained back to back for over half an hour with the cursor frozen.
    """

    def test_the_page_asked_for_is_smaller_than_the_pass_budget(self):
        """The invariant, checked directly: if a page can hold as many
        orders as the pass may fetch, one page can consume the whole
        budget and never finish."""
        assert service.ACTIVITY_PAGE_LIMIT < service.MAX_ACTIVITY_ORDER_FETCHES_PER_PASS

    def test_the_real_client_actually_takes_a_limit(self):
        """The assertion below rides on a mock, and a bare AsyncMock
        accepts any keyword: if `get_activity` had no `limit` parameter,
        the call test would still pass while production kept asking for
        500-event pages. So the real signature is checked too."""
        import inspect

        assert "limit" in inspect.signature(ml_webhook_client.get_activity).parameters

    def test_the_bridge_is_asked_for_that_limit(self, db, monkeypatch):
        """Asking without a limit gets the bridge's maximum (500), which
        is exactly the budget -- the bug."""
        activity = AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1"))
        monkeypatch.setattr(ml_webhook_client, "get_activity", activity)
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        service.drain_activity()

        assert activity.await_args.kwargs["limit"] == service.ACTIVITY_PAGE_LIMIT

    def test_a_finished_page_counts_as_advanced(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        result = service.drain_activity()

        assert result.pages_walked == 1
        assert result.pages_advanced == 1

    def test_a_page_the_budget_cannot_finish_advances_nothing(self, db, monkeypatch):
        """The safeguard still holds -- this is the case it was written
        for. What must NOT happen is that this becomes permanent."""
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=True, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)

        result = service.drain_activity()

        assert result.pages_walked == 1
        assert result.pages_advanced == 0
        stored = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert stored.activity_cursor is None

    def test_a_stall_is_logged_as_an_error_not_as_business_as_usual(self, db, monkeypatch, caplog):
        """A pass that walks pages and commits none reads like a busy
        system unless it says otherwise. Half an hour of that went
        unnoticed."""
        import logging

        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=True, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)

        with caplog.at_level(logging.INFO):
            service.drain_activity()

        assert "stalled" in caplog.text
        assert any(r.levelno >= logging.ERROR for r in caplog.records)

    def test_a_healthy_pass_does_not_cry_stall(self, db, monkeypatch, caplog):
        import logging

        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=False, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        with caplog.at_level(logging.INFO):
            service.drain_activity()

        assert "stalled" not in caplog.text


class TestTheStallAlarmNamesTheRightLever:
    """Two different ceilings end an unfinished page, and an operator does
    something DIFFERENT about each: the order budget is ours to raise, the
    pass clock means the fetches themselves got slow and raising anything
    would not help. An alarm that collapses them sends whoever reads it to
    the wrong lever."""

    def _stalling_page(self):
        return _page([_event(1), _event(2)], has_more=True, next_cursor="c1")

    def test_running_out_of_budget_says_so(self, db, monkeypatch, caplog):
        import logging

        monkeypatch.setattr(ml_webhook_client, "get_activity", AsyncMock(return_value=self._stalling_page()))
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)

        with caplog.at_level(logging.INFO):
            result = service.drain_activity()

        assert result.stalled_on_deadline is False
        assert "budget" in caplog.text

    def test_running_out_of_clock_says_so_instead(self, db, monkeypatch, caplog):
        """The case the page limit CANNOT rule out: no page size helps if
        each fetch is slower than the deadline divided by the page."""
        import logging

        monkeypatch.setattr(ml_webhook_client, "get_activity", AsyncMock(return_value=self._stalling_page()))
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        # Budget is ample; the clock is what runs out -- and it has to run
        # out MID-PAGE, not before the first page is even fetched: the
        # top-of-loop check would end the pass having walked nothing, which
        # is a clean stop, not a stall.
        llamadas = {"n": 0}

        def _reloj(started):
            llamadas["n"] += 1
            return llamadas["n"] > 2

        monkeypatch.setattr(service, "_pass_deadline_reached", _reloj)

        with caplog.at_level(logging.INFO):
            result = service.drain_activity()

        assert result.stalled_on_deadline is True
        assert "clock" in caplog.text
        assert "will not help" in caplog.text

    def test_an_unusable_cursor_does_not_also_cry_stall(self, db, monkeypatch, caplog):
        """That path already logs its own, more specific error. Adding a
        generic stall on top buries the line that actually says what
        happened."""
        import logging

        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1)], has_more=True, next_cursor=None)),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))

        with caplog.at_level(logging.INFO):
            service.drain_activity()

        assert "no usable next_cursor" in caplog.text
        assert "stalled" not in caplog.text


class TestTheProcessIsStopping:
    """A deploy asks the API to stop with a drain in progress (23/12: it held the stop 37 s). The drain ends before
    its next call to ML, writes nothing by halves, and the next one asks the same page again."""

    PAID = {"payment_id": 55, "order_id": 1, "status": "approved", "transaction_amount": 100}

    def _with_payment(self, when: datetime) -> dict:
        return {**_order(1, when=when), "payments": [{"id": 55}]}

    @pytest.fixture()
    def feed(self, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=False, next_cursor="c1")),
        )

    @staticmethod
    def _stop_after(monkeypatch, name: str, answer) -> AsyncMock:
        """The stop signal arrives while ML answers `name`."""

        def call(*_args, **_kwargs):
            monkeypatch.setattr(shutdown, "_stopping", True)
            return answer

        mock = AsyncMock(side_effect=call)
        monkeypatch.setattr(ml_webhook_client, name, mock)
        return mock

    def _cursor(self, db) -> MlOpsSyncCursor:
        db.commit()  # the fake session never does; it also expires what was read
        return db.query(MlOpsSyncCursor).filter_by(name=service.CURSOR_NAME).one()

    @pytest.mark.parametrize("during", ["get_activity", "get_order"])
    def test_it_asks_ml_for_nothing_else_and_keeps_the_cursor(self, db, feed, monkeypatch, caplog, during):
        orders = AsyncMock(return_value=_order(1))
        monkeypatch.setattr(ml_webhook_client, "get_order", orders)
        if during == "get_activity":
            self._stop_after(monkeypatch, during, _page([_event(1)], has_more=False, next_cursor="c1"))
        else:
            orders = self._stop_after(monkeypatch, during, _order(1))

        result = service.drain_activity()

        assert orders.await_count == (0 if during == "get_activity" else 1)  # of two
        assert result.error is None and result.pages_advanced == 0
        assert db.query(MlOrdersOps).count() == 0 and _unresolved(db) == []
        assert (self._cursor(db).state, self._cursor(db).activity_cursor) == ("idle", None)
        assert "stalled" not in caplog.text and "ERROR" not in [r.levelname for r in caplog.records]

    def test_the_notified_shipments_are_read_a_few_at_a_time(self, db, monkeypatch):
        ids = range(900, 900 + 3 * service.SHIPMENTS_PER_READ)
        db.add_all(MlShipmentOps(shipment_id=i, last_synced_at=datetime.now(timezone.utc)) for i in ids)
        db.commit()
        page = _page([_shipment_event(i) for i in ids], has_more=False, next_cursor="c1")
        monkeypatch.setattr(ml_webhook_client, "get_activity", AsyncMock(return_value=page))
        shipments = self._stop_after(monkeypatch, "get_shipment", None)

        result = service.drain_activity()

        assert shipments.await_count == service.SHIPMENTS_PER_READ
        assert result.error is None and self._cursor(db).activity_cursor is None

    @pytest.mark.parametrize("during, stored", [("get_shipment", 0), ("get_shipment_costs", 2)])
    def test_it_stops_between_shipments_and_between_their_costs(self, db, feed, monkeypatch, during, stored):
        orders = {i: {**_order(i), "shipping": {"id": 900 + i}} for i in (1, 2)}
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(side_effect=orders.get))
        db.add_all(
            MlShipmentOps(shipment_id=900 + i, order_id=i, last_synced_at=datetime.now(timezone.utc)) for i in (1, 2)
        )
        db.commit()
        calls = self._stop_after(monkeypatch, during, None)

        result = service.drain_activity()

        assert calls.await_count == 1
        assert db.query(MlOrdersOps).count() == stored
        assert result.error is None and self._cursor(db).activity_cursor is None

    def test_an_order_is_never_stored_without_the_payments_it_came_with(self, db, feed, monkeypatch):
        """Its payments were already complete: stored with ML's new version and the old payments, nothing would ask
        for them again and a refund would stay unseen."""
        first, second = (datetime.now(timezone.utc) - timedelta(hours=h) for h in (5, 1))
        monkeypatch.setattr(ml_webhook_client, "get_payment", AsyncMock(return_value=self.PAID))
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=self._with_payment(first)))
        service.drain_activity()
        stored = db.query(MlOrdersOps.ml_last_updated, MlOrdersOps.payments_synced_at).filter_by(order_id=1).one()
        assert stored.payments_synced_at is not None

        changed = self._with_payment(second)
        changed["payments"].append({"id": 56})
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=changed))
        self._stop_after(monkeypatch, "get_payment", self.PAID)
        service.drain_activity()
        db.commit()
        assert db.query(MlOrdersOps.ml_last_updated).filter_by(order_id=1).scalar() == stored.ml_last_updated

        # The new process asks again and gets everything.
        monkeypatch.setattr(shutdown, "_stopping", False)
        payment = AsyncMock(return_value=self.PAID)
        monkeypatch.setattr(ml_webhook_client, "get_payment", payment)
        assert service.drain_activity().error is None
        db.commit()
        assert db.query(MlOrdersOps.ml_last_updated).filter_by(order_id=1).scalar() > stored.ml_last_updated
        assert [c.args for c in payment.await_args_list] == [(55,), (56,)]


class TestBothCeilingsOnTheSamePage:
    """A page can run out of budget for some orders and out of time for
    the rest. Blaming only the clock tells an operator that raising the
    budget cannot help, when for part of that page it would."""

    def test_a_mixed_stall_says_both(self, db, monkeypatch, caplog):
        import logging

        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2), _event(3)], has_more=True, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)
        # Budget dies on the 2nd order; the clock then dies on the 3rd.
        llamadas = {"n": 0}

        def _reloj(started):
            llamadas["n"] += 1
            return llamadas["n"] > 3

        monkeypatch.setattr(service, "_pass_deadline_reached", _reloj)

        with caplog.at_level(logging.INFO):
            result = service.drain_activity()

        assert result.stalled_on_both is True
        assert result.stalled_on_deadline is False
        assert "helps only part of it" in caplog.text

    def test_a_pure_budget_stall_does_not_claim_both(self, db, monkeypatch):
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([_event(1), _event(2)], has_more=True, next_cursor="c1")),
        )
        monkeypatch.setattr(ml_webhook_client, "get_order", AsyncMock(return_value=_order(1)))
        monkeypatch.setattr(service, "MAX_ACTIVITY_ORDER_FETCHES_PER_PASS", 1)

        result = service.drain_activity()

        assert result.stalled_on_both is False
        assert result.stalled_on_deadline is False


class TestTheQuarantineRetryCannotStrandTheRunLock:
    """The quarantine retry runs BEFORE the `try/finally` that guarantees
    the run lock is released. The module docstring says closing each
    individual path that could strand the lock failed three times, so the
    release is guaranteed by STRUCTURE -- and the retry was added into the
    one gap that structure does not cover.

    A stranded lock is not a hypothetical: on 2026-09-10 the lock stayed
    held, every later pass skipped, and nothing was ingested for four days
    while `ml_activity` sat at `state='running'`.

    `upsert_order` no longer raises on a write error, but everything around
    it still can. A failing retry must cost its own pass, never the lock.
    """

    def test_a_retry_whose_COMMIT_explodes_also_leaves_the_lock_released(self, db, monkeypatch):
        """A failing COMMIT on the retry's session must not strand the lock
        either -- carrying up to fifty upserts, deletes and divergence
        inserts, that commit can genuinely fail, unlike the trivial one the
        lock block used to do.

        HONEST LIMIT, stated instead of implied: this test does not by
        itself discriminate where the retry lives. It passes whether the
        retry sits inside the `try/finally` or outside it, because in both
        shapes some enclosing handler ends up releasing the lock for THIS
        scenario. What pins the placement is its sibling below, which fails
        when the retry is moved back into the lock's own block. This one
        covers the commit path; that one covers the structure."""
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)

        class _ExplodingCommitSession:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def commit(self):
                raise RuntimeError("boom on commit")

        real_get_db = service.get_background_db
        calls = {"n": 0}

        @contextmanager
        def _maybe_exploding():
            calls["n"] += 1
            with real_get_db() as inner:
                # Only the RETRY's own session explodes on commit; the one
                # that takes the lock behaves normally.
                yield _ExplodingCommitSession(inner) if calls["n"] == 2 else inner

        monkeypatch.setattr(service, "get_background_db", _maybe_exploding)
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([], has_more=False, next_cursor="c1")),
        )

        result = service.drain_activity()

        assert result.ran is True
        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert cursor.state != "running", "the run lock was stranded by a failing commit"

    def test_a_retry_that_explodes_leaves_the_lock_released(self, db, monkeypatch):
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        monkeypatch.setattr(
            service,
            "retry_quarantined_orders",
            Mock(side_effect=RuntimeError("boom inside the retry")),
        )
        monkeypatch.setattr(
            ml_webhook_client,
            "get_activity",
            AsyncMock(return_value=_page([], has_more=False, next_cursor="c1")),
        )

        result = service.drain_activity()

        # It must NOT raise: `drain_activity` promises a result, and the
        # cron entry point logs that result instead of dying.
        assert result.ran is True
        cursor = db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one()
        assert cursor.state != "running", "the run lock was stranded -- every later pass will skip"


class TestClearResolvedUnresolvedDebts:
    """`_clear_resolved_unresolved_debts` settles an `activity_unresolved`
    debt the moment its order lands in `ml_orders_ops` -- see the
    function's own docstring for why this is safe by construction: it can
    only ever select `order_id`s that already exist in `ml_orders_ops`.
    """

    def _make_order(self, db, order_id: int, seller_id: int = 999):
        db.add(
            MlOrdersOps(
                order_id=order_id,
                seller_id=seller_id,
                ml_last_updated=datetime.now(timezone.utc),
            )
        )

    def _make_debt(self, db, order_id: int):
        db.add(_quarantined_miss(order_id))

    def test_a_debt_whose_order_exists_is_cleared(self, db):
        self._make_order(db, order_id=1)
        self._make_debt(db, order_id=1)
        db.commit()

        cleared = service._clear_resolved_unresolved_debts(db)
        db.commit()

        assert cleared == 1
        assert _unresolved(db) == []

    def test_a_debt_whose_order_does_not_exist_is_left_alone(self, db):
        # THE SAFETY TEST: order_id=2 names no row in `ml_orders_ops`.
        # This is a real, still-open miss -- clearing it would destroy
        # the only evidence of an order ML never gave back. The function
        # must be provably incapable of touching it.
        self._make_debt(db, order_id=2)
        db.commit()

        cleared = service._clear_resolved_unresolved_debts(db)
        db.commit()

        assert cleared == 0
        assert [row.order_id for row in _unresolved(db)] == [2]

    def test_a_quarantined_write_error_naming_an_existing_order_is_not_touched(self, db):
        # SAFETY: the order exists but its last write failed; the row holds ML's payload and only the replay may
        # settle it. Clearing it would drop the update the order is still owed.
        self._make_order(db, order_id=3)
        db.add(_quarantined_write_error(3))
        db.commit()

        cleared = service._clear_resolved_unresolved_debts(db)
        db.commit()

        assert cleared == 0
        assert db.get(MlOrdersOpsCuarentena, 3).raw_order == {"id": 3}

    def test_running_it_twice_is_a_no_op_the_second_time(self, db):
        self._make_order(db, order_id=4)
        self._make_debt(db, order_id=4)
        db.commit()

        first = service._clear_resolved_unresolved_debts(db)
        db.commit()
        second = service._clear_resolved_unresolved_debts(db)
        db.commit()

        assert first == 1
        assert second == 0


SHIPMENT_ID = 48137554327  # 11 digits, as in production
ORDER_ID = 2000018126384162  # 16 digits, as in production


class TestShipmentEventsAreNotOrders:
    """An activity event's `order_id` field carries the SHIPMENT id for
    `shipments`/`flex-handshakes` events. Asking ML `/orders/<shipment_id>`
    returned 404 and left a permanent false `activity_unresolved` debt
    (393 of them in production on 2026-09-30)."""

    def _debts(self, db):
        return _unresolved(db)

    def _known_order(self, db, order_id=ORDER_ID, shipping_id=SHIPMENT_ID):
        db.add(
            MlOrdersOps(
                order_id=order_id,
                seller_id=999,
                shipping_id=shipping_id,
                ml_last_updated=datetime.now(timezone.utc),
            )
        )
        db.commit()

    def _drain(self, monkeypatch, events, get_order):
        monkeypatch.setattr(ml_webhook_client, "get_activity", AsyncMock(return_value=_page(events, next_cursor="c1")))
        mock = AsyncMock(side_effect=get_order)
        monkeypatch.setattr(ml_webhook_client, "get_order", mock)
        result = service.drain_activity()
        assert result.error is None
        return result, mock

    def test_a_shipment_id_is_never_asked_to_ml_as_an_order_and_leaves_no_debt(self, db, monkeypatch):
        _, get_order = self._drain(monkeypatch, [_shipment_event(SHIPMENT_ID)], lambda oid: None)

        called = [c.args[0] for c in get_order.call_args_list]
        assert SHIPMENT_ID not in called
        assert self._debts(db) == []

    def test_a_shipment_event_refreshes_the_order_that_owns_that_shipment(self, db, monkeypatch):
        self._known_order(db)

        result, get_order = self._drain(
            monkeypatch, [_shipment_event(SHIPMENT_ID)], lambda oid: _order(oid) if oid == ORDER_ID else None
        )

        assert [c.args[0] for c in get_order.call_args_list] == [ORDER_ID]
        assert result.orders_resolved == 1
        assert self._debts(db) == []

    def test_a_flex_handshake_event_is_translated_the_same_way(self, db, monkeypatch):
        self._known_order(db)

        _, get_order = self._drain(
            monkeypatch, [_flex_event(SHIPMENT_ID)], lambda oid: _order(oid) if oid == ORDER_ID else None
        )

        assert [c.args[0] for c in get_order.call_args_list] == [ORDER_ID]
        assert self._debts(db) == []

    def test_a_shipment_event_rereads_the_shipment_itself_even_if_its_order_does_not_answer(self, db, monkeypatch):
        """17/12 incident: ML moves a shipment (label printed from ML, pack split) without its order, so re-reading
        only the order left our row `ready_to_print` for good."""
        self._known_order(db)
        an_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
        db.add(
            MlShipmentOps(
                shipment_id=SHIPMENT_ID,
                order_id=ORDER_ID,
                status="ready_to_ship",
                substatus="ready_to_print",
                logistic_type="self_service",
                last_updated=an_hour_ago,
            )
        )
        db.commit()
        printed = {
            "id": SHIPMENT_ID,
            "order_id": ORDER_ID,
            "status": "ready_to_ship",
            "substatus": "printed",
            "logistic_type": "self_service",
            "last_updated": datetime.now(timezone.utc).isoformat(),
        }
        get_shipment = AsyncMock(return_value=printed)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", get_shipment)

        result, _ = self._drain(monkeypatch, [_shipment_event(SHIPMENT_ID), _flex_event(SHIPMENT_ID)], lambda oid: None)

        db.expire_all()
        row = db.get(MlShipmentOps, SHIPMENT_ID)
        assert (row.status, row.substatus) == ("ready_to_ship", "printed")
        # Marked notified before the re-read (a print asks ML live until a later read stores it).
        assert row.notified_at is not None
        assert result.shipments_refreshed == 1
        assert [c.args[0] for c in get_shipment.call_args_list] == [SHIPMENT_ID]

    def test_a_failing_shipment_reread_never_holds_the_drain_back(self, db, monkeypatch):
        self._known_order(db)

        intentos = []

        def _boom(ids, timeout):
            intentos.append((ids, timeout))
            raise RuntimeError("proxy down")

        monkeypatch.setattr(service, "_held_shipments_to_refresh", lambda events, seen: [SHIPMENT_ID])
        monkeypatch.setattr(shipment_refresh, "refresh_shipments", _boom)

        result, _ = self._drain(monkeypatch, [_shipment_event(SHIPMENT_ID)], lambda oid: None)

        # The re-read really ran (with the pass's remaining time) and really failed: the drain still advanced.
        assert len(intentos) == 1 and intentos[0][0] == [SHIPMENT_ID] and intentos[0][1] > 0
        assert result.pages_advanced == 1 and result.shipments_refreshed == 0

    def test_a_shipment_event_for_a_shipment_we_do_not_hold_reads_nothing_from_ml(self, db, monkeypatch):
        get_shipment = AsyncMock(return_value=None)
        monkeypatch.setattr(ml_webhook_client, "get_shipment", get_shipment)

        result, _ = self._drain(monkeypatch, [_shipment_event(SHIPMENT_ID)], lambda oid: None)

        get_shipment.assert_not_called()
        assert result.shipments_refreshed == 0

    def test_a_shipment_and_an_order_event_for_the_same_order_fetch_it_once(self, db, monkeypatch):
        self._known_order(db)

        _, get_order = self._drain(
            monkeypatch,
            [_event(ORDER_ID), _shipment_event(SHIPMENT_ID), _flex_event(SHIPMENT_ID)],
            lambda oid: _order(oid) if oid == ORDER_ID else None,
        )

        assert [c.args[0] for c in get_order.call_args_list] == [ORDER_ID]

    def test_dedup_holds_across_pages_for_a_shipment_translated_order(self, db, monkeypatch):
        self._known_order(db)
        page1 = _page([_event(ORDER_ID)], has_more=True, next_cursor="c1")
        page2 = _page([_shipment_event(SHIPMENT_ID)], has_more=False, next_cursor="c2")
        monkeypatch.setattr(ml_webhook_client, "get_activity", AsyncMock(side_effect=[page1, page2]))
        get_order = AsyncMock(side_effect=lambda oid: _order(oid))
        monkeypatch.setattr(ml_webhook_client, "get_order", get_order)

        service.drain_activity()

        assert [c.args[0] for c in get_order.call_args_list] == [ORDER_ID]

    def test_a_shipment_whose_order_is_not_in_our_db_is_ignored_without_debt(self, db, monkeypatch):
        result, get_order = self._drain(
            monkeypatch, [_shipment_event(SHIPMENT_ID), _flex_event(SHIPMENT_ID)], lambda oid: None
        )

        get_order.assert_not_called()
        assert self._debts(db) == []
        assert db.query(MlOpsSyncCursor).filter_by(name="ml_activity").one().activity_cursor == "c1"

    @pytest.mark.parametrize(
        "topic,resource",
        [
            ("items", "/items/MLA1234567890"),
            ("questions", "/questions/13000000000"),
            ("payments", "/collections/123456789"),
            ("orders_v2", "/orders/"),
            ("shipments", "/shipments/not-a-number"),
            ("x", ""),
        ],
    )
    def test_any_other_resource_is_ignored_without_debt(self, db, monkeypatch, topic, resource):
        self._known_order(db, order_id=ORDER_ID, shipping_id=12345678901)

        _, get_order = self._drain(monkeypatch, [_other_event(topic, resource, 12345678901)], lambda oid: None)

        get_order.assert_not_called()
        assert self._debts(db) == []

    def test_an_order_event_still_records_a_debt_when_ml_says_nothing(self, db, monkeypatch):
        """Unchanged behaviour for real order events."""
        _, get_order = self._drain(monkeypatch, [_event(ORDER_ID)], lambda oid: None)

        assert [c.args[0] for c in get_order.call_args_list] == [ORDER_ID]
        assert [d.order_id for d in self._debts(db)] == [ORDER_ID]

    def test_an_event_whose_resource_is_missing_is_ignored(self, db, monkeypatch):
        event = _event(ORDER_ID)
        del event["resource"]

        _, get_order = self._drain(monkeypatch, [event], lambda oid: None)

        get_order.assert_not_called()
        assert self._debts(db) == []


class TestClearShipmentIdDebts:
    """Existing false debts (the shipment id recorded as if it were an
    order) self-heal in the sweep pass."""

    def _order(self, db, order_id, shipping_id):
        db.add(
            MlOrdersOps(
                order_id=order_id, seller_id=999, shipping_id=shipping_id, ml_last_updated=datetime.now(timezone.utc)
            )
        )

    def _debt(self, db, order_id):
        db.add(_quarantined_miss(order_id))

    def test_a_debt_whose_id_is_a_known_shipping_id_is_cleared(self, db):
        self._order(db, ORDER_ID, SHIPMENT_ID)
        self._debt(db, SHIPMENT_ID)
        db.commit()

        cleared = service._clear_shipment_id_unresolved_debts(db)
        db.commit()

        assert cleared == 1
        assert _unresolved(db) == []

    def test_a_debt_whose_id_is_not_a_known_shipping_id_is_left_alone(self, db):
        # THE SAFETY TEST. 48999999999 is neither a shipping_id nor an
        # order we hold: a real, still-open miss. It must survive, even
        # while a different, known shipping_id exists beside it.
        self._order(db, ORDER_ID, SHIPMENT_ID)
        self._order(db, 2000018126384163, None)  # NULL shipping_id must not match anything
        self._debt(db, 48999999999)
        self._debt(db, 2000018126384999)
        db.commit()

        cleared = service._clear_shipment_id_unresolved_debts(db)
        db.commit()

        assert cleared == 0
        assert [d.order_id for d in _unresolved(db)] == [48999999999, 2000018126384999]

    def test_a_quarantined_write_error_naming_a_shipping_id_is_not_touched(self, db):
        self._order(db, ORDER_ID, SHIPMENT_ID)
        db.add(_quarantined_write_error(SHIPMENT_ID))
        db.commit()

        cleared = service._clear_shipment_id_unresolved_debts(db)
        db.commit()

        assert cleared == 0
        assert db.get(MlOrdersOpsCuarentena, SHIPMENT_ID).raw_order == {"id": SHIPMENT_ID}

    def test_running_it_twice_is_a_no_op_the_second_time(self, db):
        self._order(db, ORDER_ID, SHIPMENT_ID)
        self._debt(db, SHIPMENT_ID)
        db.commit()

        first = service._clear_shipment_id_unresolved_debts(db)
        db.commit()
        second = service._clear_shipment_id_unresolved_debts(db)

        assert (first, second) == (1, 0)
