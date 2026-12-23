"""`item_taxes.sync`: the full item-taxes sync at 04:00 and every hour of 06-21 Argentina time, in the worker. No cron.

A tax change in GBP (for example 10.5% -> 21%) does not move `item_LastUpdate`, so the incremental item sync never sees
it; only the full read brings it. As a cron line it was merged and stayed uninstalled for nine days.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models.tb_item_taxes import TBItemTaxes
from app.services import erp_item_taxes_sync as service
from app.workers.context import WorkerContext
from app.workers.handlers import item_taxes_sync
from app.workers.handlers.item_taxes_sync import ItemTaxesSyncHandler
from app.workers.registry import REGISTRY
from app.workers.scheduling import ARGENTINA_TZ
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

OK = {"insertados": 3, "items_reemplazados": 2}
EMPTY = {"insertados": 0, "items_reemplazados": 0}


def at(hour: int, minute: int = 0, day: int = 23) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ARGENTINA_TZ)


class Runs:
    """The handler with a clock set by hand and a fake sync that records when it was called."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.handler = ItemTaxesSyncHandler()
        self.now = at(0)
        self.result: dict = dict(OK)
        self.calls: list[datetime] = []
        self.timeouts: list[float] = []
        monkeypatch.setattr(item_taxes_sync, "_now", lambda: self.now)
        monkeypatch.setattr(item_taxes_sync, "get_background_db", MagicMock())
        monkeypatch.setattr(item_taxes_sync, "sync_item_taxes_full", self._sync)

    async def _sync(self, db, *, timeout: float) -> dict:
        self.calls.append(self.now)
        self.timeouts.append(timeout)
        return dict(self.result)

    def run(self, now: datetime, *, seconds: float = 600):
        self.now = now
        return self.handler.run(WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=seconds)))


@pytest.fixture()
def runs(monkeypatch: pytest.MonkeyPatch) -> Runs:
    return Runs(monkeypatch)


def test_registered_in_the_main_worker_in_its_own_thread() -> None:
    (handler,) = [h for h in REGISTRY if h.name == "item_taxes.sync"]
    # Its call takes long: in the drain pass it would delay the sales drain.
    assert handler.own_thread is True
    assert handler.channels == ()
    assert handler.interval == timedelta(minutes=5)


def test_a_whole_day_runs_once_at_04_and_once_every_hour_from_06_to_21(runs: Runs) -> None:
    runs.run(at(23, 59, day=22))  # the start of the worker, the night before
    runs.calls.clear()

    now = at(0, 2)
    while now < at(0, 0, day=24):
        assert runs.run(now).success
        now += timedelta(minutes=5)

    # Ticks at :02, :07...: the first one after 04:00 and after minute 20 of each hour.
    assert [(call.hour, call.minute) for call in runs.calls] == [(4, 2), *((hour, 22) for hour in range(6, 22))]


def test_a_restarted_worker_syncs_at_once_inside_the_working_day(runs: Runs) -> None:
    result = runs.run(at(14, 37))

    assert runs.calls == [at(14, 37)]
    assert result.detail["insertados"] == 3


def test_a_failed_run_is_visible_and_retried_on_the_next_tick(runs: Runs) -> None:
    runs.result = {**EMPTY, "error": "ConnectError: GBP down"}
    failed = runs.run(at(9, 0))
    runs.result = dict(OK)
    retried = runs.run(at(9, 5))

    assert (failed.success, failed.error) == (False, "ConnectError: GBP down")
    assert retried.success
    assert len(runs.calls) == 2


def test_while_gbp_is_down_the_retries_space_out_and_every_tick_says_so(runs: Runs) -> None:
    runs.result = {**EMPTY, "error": "ConnectError: GBP down"}
    start = at(9, 0)

    results = [runs.run(start + timedelta(minutes=5 * tick)) for tick in range(60)]  # five hours

    waits = [(b - a) // timedelta(minutes=1) for a, b in zip(runs.calls, runs.calls[1:])]
    assert waits == [5, 10, 20, 40, 60, 60, 60]
    assert not any(result.success for result in results)
    assert {result.error for result in results} == {"ConnectError: GBP down"}


def test_after_it_works_again_the_next_failure_is_retried_soon(runs: Runs) -> None:
    runs.result = {**EMPTY, "error": "down"}
    runs.run(at(9, 0))
    runs.run(at(9, 5))
    runs.result = dict(OK)
    assert runs.run(at(9, 15)).success
    runs.result = {**EMPTY, "error": "down"}
    runs.run(at(9, 20))
    runs.result = dict(OK)

    assert runs.run(at(9, 25)).success


def test_an_empty_answer_from_gbp_is_a_failure_not_a_green_run(runs: Runs) -> None:
    runs.result = dict(EMPTY)

    result = runs.run(at(9, 0))

    assert not result.success
    assert result.error


def test_an_exception_is_a_failed_run_and_is_retried(runs: Runs, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(item_taxes_sync, "sync_item_taxes_full", AsyncMock(side_effect=RuntimeError("boom")))
    assert not runs.run(at(9, 0)).success
    monkeypatch.setattr(item_taxes_sync, "sync_item_taxes_full", runs._sync)
    assert runs.run(at(9, 5)).detail["insertados"] == 3


def test_a_tick_with_nothing_to_do_still_shows_the_last_real_run(runs: Runs) -> None:
    runs.run(at(9, 0))

    result = runs.run(at(9, 5))

    assert result.success
    assert len(runs.calls) == 1
    assert result.detail["ultima"]["insertados"] == 3
    assert result.detail["ultima"]["at"] == at(9, 0).isoformat()


def test_the_read_is_bounded_by_the_handler_deadline(runs: Runs) -> None:
    runs.run(at(9, 0), seconds=100)

    assert 90 < runs.timeouts[0] <= 100


# --- the service: the bound and the one-writer lock ---------------------------------------------


def _client(monkeypatch: pytest.MonkeyPatch, get) -> None:
    client = AsyncMock()
    client.get = get
    client.__aenter__.return_value = client
    client.__aexit__.return_value = False
    monkeypatch.setattr(service.httpx, "AsyncClient", MagicMock(return_value=client))


def _answer(tax_id: int) -> AsyncMock:
    row = {"comp_id": 1, "item_id": 42, "tax_id": tax_id, "tax_class": 1}
    return AsyncMock(return_value=MagicMock(json=MagicMock(return_value=[row])))


def test_a_gbp_that_never_answers_is_cut_and_named(db, monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(*_args, **_kwargs):
        await asyncio.sleep(30)

    _client(monkeypatch, hang)

    result = asyncio.run(service.sync_item_taxes_full(db, timeout=0.05))

    assert "TimeoutError" in result["error"]


@pytest.fixture()
def pg_engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"item_taxes_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        TBItemTaxes.__table__.create(bind=engine)
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.mark.postgres
def test_two_syncs_never_write_at_the_same_time(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    session = sessionmaker(bind=pg_engine)
    with session() as db:
        db.add(TBItemTaxes(comp_id=1, item_id=42, tax_id=5, tax_class="1"))
        db.commit()
    _client(monkeypatch, _answer(8))

    with session() as other, session() as db:
        other.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": service.WRITE_LOCK_KEY})
        blocked = asyncio.run(service.sync_item_taxes_full(db))
        assert "otra corrida" in blocked["error"]
        assert db.query(TBItemTaxes.tax_id).scalar() == 5
        db.rollback()

        other.rollback()
        assert asyncio.run(service.sync_item_taxes_full(db))["insertados"] == 1
        assert db.query(TBItemTaxes.tax_id).scalar() == 8


@pytest.mark.postgres
def test_a_write_blocked_by_another_session_gives_up(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    session = sessionmaker(bind=pg_engine)
    with session() as db:
        db.add(TBItemTaxes(comp_id=1, item_id=42, tax_id=5, tax_class="1"))
        db.commit()
    _client(monkeypatch, _answer(8))
    monkeypatch.setattr(service, "WRITE_LOCK_TIMEOUT", "200ms")

    with session() as other, session() as db:
        other.execute(text("UPDATE tb_item_taxes SET tax_class = '9'"))
        # Without the limit this would wait for `other` forever.
        db.execute(text("SET statement_timeout = '10s'"))
        db.commit()
        result = asyncio.run(service.sync_item_taxes_full(db))

    assert "lock timeout" in result["error"]
