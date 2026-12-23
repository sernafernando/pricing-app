"""`scheduled_jobs.watch`: the main worker tells the owner when the process of the scheduled jobs stops."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.workers.context import JobResult, WorkerContext
from app.workers.handlers import scheduled_jobs_watch
from app.workers.handlers.scheduled_jobs_watch import ScheduledJobsWatch
from app.workers.registry import REGISTRY
from app.workers.scheduled.runner import run_scheduled_jobs

NOW = datetime(2026, 12, 23, 15, tzinfo=UTC)


class World:
    def __init__(self) -> None:
        self.last_run: datetime | None = NOW
        self.previous: dict[str, Any] = {}
        self.sent: list[str] = []
        self.taken = True

    def tick(self) -> JobResult:
        def alert(message: str) -> bool:
            self.sent.append(message)
            return self.taken

        # A new handler each time: what it knows survives a restart of the worker.
        handler = ScheduledJobsWatch(read=lambda: (self.last_run, self.previous), clock=lambda: NOW, alert=alert)
        result = handler.run(WorkerContext(deadline=NOW))
        self.previous = {"last_result": {"detail": result.detail}}
        return result


@pytest.fixture()
def world() -> World:
    return World()


def test_nothing_is_said_while_the_jobs_run(world: World) -> None:
    world.last_run = NOW - timedelta(minutes=14)

    assert world.tick().success
    assert world.sent == []


def test_nothing_is_said_where_the_process_was_never_installed(world: World) -> None:
    world.last_run = None

    assert world.tick().success
    assert world.sent == []


def test_a_stop_is_told_once_and_so_is_the_return(world: World) -> None:
    world.last_run = NOW - timedelta(minutes=16)

    assert not world.tick().success
    assert not world.tick().success
    assert len(world.sent) == 1 and "pricing-worker-jobs" in world.sent[0]

    world.last_run = NOW
    assert world.tick().success
    assert world.tick().success
    assert len(world.sent) == 2 and "volvieron" in world.sent[1]


def test_a_message_that_does_not_go_out_is_sent_again(world: World) -> None:
    world.last_run, world.taken = NOW - timedelta(hours=1), False
    world.tick()
    world.taken = True
    world.tick()
    world.tick()

    assert len(world.sent) == 2


def test_the_main_worker_runs_it_and_it_reads_the_row_of_the_jobs() -> None:
    assert [h for h in REGISTRY if h.name == "scheduled_jobs.watch"] == [scheduled_jobs_watch.watch]
    assert scheduled_jobs_watch.WATCHED == run_scheduled_jobs.name
    assert run_scheduled_jobs.name not in {h.name for h in REGISTRY}
