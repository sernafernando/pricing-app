"""When a scheduled job is due: a cron expression read in Argentina time.

Only what our jobs use: `*`, numbers, lists, ranges and steps. Restricting the day of the month AND the day of the week
at once is refused, because cron joins them with OR and nobody expects that.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.workers.scheduling import ARGENTINA_TZ

_FIELDS = (("minute", 0, 59), ("hour", 0, 23), ("day", 1, 31), ("month", 1, 12), ("weekday", 0, 7))
# A job last run longer ago than this has one lost slot like any other: the search never goes further back.
MAX_LOOKBACK = timedelta(days=32)


def _values(field: str, name: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for part in field.split(","):
        span, slash, step_text = part.partition("/")
        first_text, dash, last_text = span.partition("-")
        try:
            step = int(step_text) if slash else 1
            if span == "*":
                first, last = low, high
            else:
                first = int(first_text)
                last = int(last_text) if dash else first
        except ValueError as exc:
            raise ValueError(f"{name}: cannot read {part!r}") from exc
        if step < 1 or not low <= first <= last <= high or (slash and span != "*" and not dash):
            raise ValueError(f"{name}: {part!r} is out of {low}-{high}")
        values.update(range(first, last + 1, step))
    return frozenset(values)


class Schedule:
    def __init__(self, expression: str) -> None:
        fields = expression.split()
        if len(fields) != len(_FIELDS):
            raise ValueError(f"{expression!r} needs {len(_FIELDS)} fields")
        self.expression = expression
        minute, hour, day, month, weekday = (
            _values(field, *limits) for field, limits in zip(fields, _FIELDS, strict=True)
        )
        if fields[2] != "*" and fields[4] != "*":
            raise ValueError(f"{expression!r} restricts both the day of the month and the day of the week")
        self._minute, self._hour, self._day, self._month = minute, hour, day, month
        self._weekday = frozenset(value % 7 for value in weekday)  # 0 and 7 are Sunday

    def _matches(self, moment: datetime) -> bool:
        return (
            moment.minute in self._minute
            and moment.hour in self._hour
            and moment.day in self._day
            and moment.month in self._month
            and moment.isoweekday() % 7 in self._weekday
        )

    def latest(self, *, after: datetime, until: datetime) -> datetime | None:
        """The latest slot in (after, until], or None."""
        after = max(after, until - MAX_LOOKBACK)
        moment = until.astimezone(ARGENTINA_TZ).replace(second=0, microsecond=0)
        while moment > after:
            if self._matches(moment):
                return moment
            moment -= timedelta(minutes=1)
        return None
