"""`padron.arca`: only at night, only with the switch on, in short runs; ARCA down pauses it instead of retrying on
every pass, and it never fails the worker."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import OperationalError

from app.services.partner_tax.refresh import NightSummary
from app.workers.context import WorkerContext
from app.workers.handlers import padron_arca
from app.workers.registry import REGISTRY

NIGHT = datetime(2026, 12, 23, 5, 0, tzinfo=UTC)  # 02:00 in Argentina


@pytest.fixture()
def clock(monkeypatch):
    class Clock(datetime):
        current = NIGHT

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(padron_arca, "datetime", Clock)
    return Clock


@pytest.fixture()
def runs(monkeypatch):
    calls: list[dict] = []
    outcome: dict = {"value": NightSummary(asked=1)}

    async def fake(open_session, **kwargs):
        calls.append(kwargs)
        if isinstance(outcome["value"], Exception):
            raise outcome["value"]
        return outcome["value"]

    monkeypatch.setattr(padron_arca.refresh, "run_night", fake)
    return calls, outcome


def _ctx(seconds: int = 45, stop=lambda: False) -> WorkerContext:
    return WorkerContext(deadline=NIGHT + timedelta(seconds=seconds), stop_requested=stop)


def test_registered_every_2_minutes_in_the_drain_pass() -> None:
    assert padron_arca.handler in REGISTRY
    assert padron_arca.handler.interval == timedelta(minutes=2)
    # Its own thread would share the process-wide AFIP client with the TN jobs.
    assert not getattr(padron_arca.handler, "own_thread", False)


@pytest.mark.parametrize(("hour_utc", "ran"), [(3, False), (4, True), (8, True), (9, False), (15, False)])
def test_runs_only_from_1_to_6_in_argentina(clock, runs, hour_utc, ran) -> None:
    clock.current = NIGHT.replace(hour=hour_utc)

    result = padron_arca.PadronArcaHandler().run(_ctx())

    assert result.success is True
    assert bool(runs[0]) is ran


def test_the_night_belongs_to_the_argentine_date(clock, runs) -> None:
    padron_arca.PadronArcaHandler().run(_ctx())

    assert runs[0][0]["today"].isoformat() == "2026-12-23"


def test_no_call_starts_without_time_for_a_whole_timeout_or_when_stopping(clock, runs) -> None:
    job = padron_arca.PadronArcaHandler()
    job.run(_ctx(seconds=16))
    job.run(_ctx(seconds=14))
    job.run(_ctx(stop=lambda: True))

    assert [call["keep_going"]() for call in runs[0]] == [True, False, False]


def test_switch_off_is_reported(clock, runs) -> None:
    runs[1]["value"] = None

    assert padron_arca.PadronArcaHandler().run(_ctx()).detail == {"skipped": "disabled"}


@pytest.mark.parametrize("outcome", [NightSummary(arca_down=True), OperationalError("dato privado", {}, Exception())])
def test_a_failure_pauses_30_minutes_and_never_fails_the_worker(clock, runs, outcome) -> None:
    runs[1]["value"] = outcome
    job = padron_arca.PadronArcaHandler()

    first = job.run(_ctx())
    clock.current = NIGHT + timedelta(minutes=29)
    second = job.run(_ctx())
    clock.current = NIGHT + timedelta(minutes=30)
    job.run(_ctx())

    assert first.success and second.success
    assert "dato privado" not in str(first)
    assert second.detail == {"skipped": "arca_down"}
    assert len(runs[0]) == 2
