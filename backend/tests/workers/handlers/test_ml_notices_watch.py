"""`ml_notices.watch`: the main worker tells the owner when Mercado Libre's notices are late."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.workers.context import JobResult, WorkerContext
from app.workers.handlers import ml_notices_watch
from app.workers.handlers.ml_notices_watch import MlNoticesWatch
from app.workers.registry import REGISTRY
from app.workers.runtime import WorkerRuntime

NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)


class World:
    def __init__(self) -> None:
        self.now = NOW
        self.answer: httpx.Response | Exception = self.waiting(0, 0)
        self.previous: dict[str, Any] = {}
        self.sent: list[str] = []
        self.taken = True

    @staticmethod
    def waiting(pending: int, seconds: int) -> httpx.Response:
        body = {"notices": {"pending": pending, "retrying": 0, "oldest_seconds": seconds}, "line": {}}
        return httpx.Response(200, json=body, request=httpx.Request("GET", "http://ml-webhook"))

    def tick(self) -> JobResult:
        def alert(message: str) -> bool:
            self.sent.append(message)
            return self.taken

        # A new handler each time: what it knows survives a restart of the worker.
        handler = MlNoticesWatch(previous=lambda: self.previous, clock=lambda: self.now, alert=alert)
        result = handler.run(WorkerContext(deadline=self.now))
        self.previous = result.detail
        self.now += timedelta(minutes=1)
        return result


@pytest.fixture()
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    world = World()

    def get(url: str, **_: Any) -> httpx.Response:
        assert url.endswith("/api/ml/queue-status")
        if isinstance(world.answer, Exception):
            raise world.answer
        return world.answer

    monkeypatch.setattr(ml_notices_watch.httpx, "get", get)
    return world


def test_nothing_is_said_up_to_five_minutes(world: World) -> None:
    world.answer = world.waiting(40, 300)

    assert world.tick().success
    assert world.sent == []


def test_a_delay_is_told_once_with_how_many_and_so_is_the_return(world: World) -> None:
    world.answer = world.waiting(312, 420)
    assert not world.tick().success
    assert not world.tick().success
    assert len(world.sent) == 1 and "7 minutos" in world.sent[0] and "312" in world.sent[0]

    world.answer = world.waiting(20, 200)  # under the limit, but not up to date yet
    assert world.tick().success
    assert len(world.sent) == 1

    world.answer = world.waiting(0, 0)
    world.tick()
    world.tick()
    assert len(world.sent) == 2 and "al día" in world.sent[1]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("refused"),
        httpx.Response(502, request=httpx.Request("GET", "http://ml-webhook")),
        httpx.Response(200, text="<html>", request=httpx.Request("GET", "http://ml-webhook")),
    ],
)
def test_an_ml_webhook_that_does_not_answer_is_told_after_five_minutes(
    world: World, answer: httpx.Response | Exception
) -> None:
    world.answer = answer
    for _ in range(6):
        assert world.tick().success
    assert world.sent == []

    assert not world.tick().success
    world.tick()
    assert len(world.sent) == 1 and "no contesta desde las 12:00" in world.sent[0]

    world.answer = world.waiting(0, 0)
    world.tick()
    assert len(world.sent) == 2


def test_a_restart_of_ml_webhook_says_nothing(world: World) -> None:
    for answer in (httpx.ConnectError("refused"), world.waiting(3, 20)) * 5:
        world.answer = answer
        world.tick()

    assert world.sent == []


def test_an_ml_webhook_without_the_status_yet_says_nothing(world: World) -> None:
    world.answer = httpx.Response(404, request=httpx.Request("GET", "http://ml-webhook"))

    assert world.tick().success
    assert world.sent == []


def test_a_message_that_does_not_go_out_is_sent_again(world: World) -> None:
    world.answer, world.taken = world.waiting(5, 900), False
    world.tick()
    world.taken = True
    world.tick()
    world.tick()

    assert len(world.sent) == 2


def test_the_main_worker_runs_it() -> None:
    assert [h for h in REGISTRY if h.name == "ml_notices.watch"] == [ml_notices_watch.watch]


class _Sales:
    """Stands for the sales recalculation, which shares the worker with the watch."""

    name = "order_metrics.drain"
    channels = ("test_channel",)
    interval = None
    run_at_local = None

    def __init__(self) -> None:
        self.runs = 0

    def run(self, ctx: WorkerContext) -> JobResult:
        self.runs += 1
        return JobResult(success=True)


@pytest.mark.postgres
def test_a_hung_ml_webhook_does_not_hold_back_the_other_handlers(
    monkeypatch: pytest.MonkeyPatch, pg_worker_engine: Any
) -> None:
    monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=pg_worker_engine))
    with pg_worker_engine.begin() as conn:
        conn.execute(text("DELETE FROM worker_job_state"))
    asked, release = threading.Event(), threading.Event()

    def hung() -> dict[str, Any]:
        asked.set()
        release.wait(10)
        raise httpx.ReadTimeout("no answer")

    sales = _Sales()
    runtime = WorkerRuntime(registry=[MlNoticesWatch(fetch=hung), sales], direct_url=None)
    passes = threading.Thread(target=lambda: (runtime.drain_once(), runtime.drain_once()), daemon=True)
    runtime.start_own_threads()
    try:
        passes.start()
        assert asked.wait(5)  # it does ask, and gets no answer
        passes.join(5)
        assert not passes.is_alive()
        assert sales.runs == 2
    finally:
        runtime.stop()
        release.set()
        passes.join(5)
        runtime.join_own_threads(timeout=5)
        with pg_worker_engine.begin() as conn:
            conn.execute(text("DELETE FROM worker_job_state"))
