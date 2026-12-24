"""Cron expressions of the scheduled jobs, read in Argentina time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.workers.scheduled.schedule import Schedule
from app.workers.scheduling import ARGENTINA_TZ


def art(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ARGENTINA_TZ)


def slots(expression: str, start: str, end: str) -> list[str]:
    """Every slot in (start, end], found the way the runner does: always the latest one."""
    found: list[str] = []
    schedule, upper = Schedule(expression), art(end)
    while (slot := schedule.latest(after=art(start), until=upper)) is not None:
        found.append(slot.strftime("%d %H:%M"))
        upper = slot - timedelta(minutes=1)
    return found[::-1]


def test_every_ten_minutes_only_inside_its_hours() -> None:
    day = slots("*/10 6-21 * * *", "2026-12-23T00:00", "2026-12-23T23:59")
    assert len(day) == 96
    assert (day[0], day[-1]) == ("23 06:00", "23 21:50")


def test_a_list_of_minutes() -> None:
    assert slots("9,24,39,54 6-21 * * *", "2026-12-23T05:59", "2026-12-23T07:10") == [
        "23 06:09",
        "23 06:24",
        "23 06:39",
        "23 06:54",
        "23 07:09",
    ]


def test_sunday_is_zero_and_seven() -> None:
    for day in ("0", "7"):
        assert slots(f"10 2 * * {day}", "2026-12-20T00:00", "2026-12-28T00:00") == ["20 02:10", "27 02:10"]


def test_days_of_the_month() -> None:
    assert slots("30 2 1,15 * *", "2026-12-01T00:00", "2026-12-31T00:00") == ["01 02:30", "15 02:30"]


def test_the_slot_already_handled_is_not_given_again() -> None:
    schedule = Schedule("0 3 * * *")
    assert schedule.latest(after=art("2026-12-23T03:00"), until=art("2026-12-23T12:00")) is None


def test_it_reads_the_clock_in_argentina_time_whatever_the_zone_of_the_arguments() -> None:
    slot = Schedule("0 3 * * *").latest(
        after=datetime(2026, 12, 23, 5, 0, tzinfo=UTC), until=datetime(2026, 12, 23, 6, 0, tzinfo=UTC)
    )
    assert slot == art("2026-12-23T03:00")


@pytest.mark.parametrize(
    "bad", ["* * * *", "61 * * * *", "* 25 * * *", "*/0 * * * *", "a * * * *", "5-1 * * * *", "0 0 1 * 1"]
)
def test_an_expression_it_cannot_honour_is_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        Schedule(bad)
