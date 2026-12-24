"""The scheduled jobs' state on the real `worker_job_state` table."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.models.worker_job_state import WorkerJobState
from app.workers.scheduled import store as store_module
from app.workers.scheduled.store import WorkerJobStateStore
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

NOW = datetime(2026, 12, 23, 15, tzinfo=UTC)


@pytest.fixture
def times(monkeypatch: pytest.MonkeyPatch) -> Iterator:
    with throwaway_schema("jobs_store", [WorkerJobState.__table__]) as engine:

        @contextmanager
        def background_db() -> Iterator[Session]:
            with sessionmaker(bind=engine, autoflush=False)() as db:
                yield db

        monkeypatch.setattr(store_module, "get_background_db", background_db)

        def read() -> tuple:
            with engine.connect() as conn:
                return tuple(conn.execute(text("SELECT last_run_at, last_success_at FROM worker_job_state")).one())

        yield read


def test_a_run_is_kept_and_read_back_after_a_restart(times) -> None:
    store = WorkerJobStateStore()

    store.save("cron.x", {"done_slot": "a"}, at=NOW, success=None)
    assert times() == (None, None)  # seen for the first time, not run yet

    store.save("cron.x", {"done_slot": "b", "failures": 0}, at=NOW, success=True)
    assert times() == (NOW, NOW)

    later = NOW + timedelta(minutes=5)
    store.save("cron.x", {"done_slot": "b", "failures": 1}, at=later, success=False)
    assert times() == (later, NOW)

    assert WorkerJobStateStore().load(["cron.x", "cron.y"]) == {"cron.x": {"done_slot": "b", "failures": 1}}
