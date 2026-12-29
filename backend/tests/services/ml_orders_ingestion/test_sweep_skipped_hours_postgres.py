"""The rows that keep the hours the sweep could not list, on a real PostgreSQL."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest

from app.models.ml_orders_ops import MlOpsSyncCursor
from app.services.ml_orders_ingestion import sweep_service

HOUR = datetime(2026, 12, 28, 19, tzinfo=timezone.utc)


@pytest.mark.postgres
def test_an_hour_is_kept_once_in_order_and_apart_from_the_other_cursors(pg_orders_ops_db, monkeypatch):
    db = pg_orders_ops_db
    MlOpsSyncCursor.__table__.create(db.connection(), checkfirst=True)  # rolled back with the test
    monkeypatch.setattr(sweep_service, "get_background_db", lambda: nullcontext(db))
    for name in ("sweep", "sweepXskipped:other"):  # `_` is a wildcard in LIKE: this one must not match
        db.add(MlOpsSyncCursor(name=name, state="idle"))
    argentina = timezone(timedelta(hours=-3))

    sweep_service._remember_skipped_hour(HOUR + timedelta(hours=2))
    sweep_service._remember_skipped_hour(HOUR)
    sweep_service._remember_skipped_hour(HOUR.astimezone(argentina) + timedelta(minutes=24))  # the same hour again
    db.flush()
    db.expire_all()

    rows = sweep_service._skipped_windows(db)
    assert [row.name for row in rows] == ["sweep_skipped:2026-12-28T19Z", "sweep_skipped:2026-12-28T21Z"]
    assert (rows[0].window_from, rows[0].window_to, rows[0].state) == (HOUR, HOUR + timedelta(hours=1), "error")
