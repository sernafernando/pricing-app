"""Who answered for a chat, and when (owner 30/12: "no debería computarse durante ese periodo"): while a loan that
answers lasts, the chats it covers count for whoever covers them, never for the line's seller. Used by Mi día
(`crm_whatsapp_conversaciones`), which attributes each message to who had the chat at that moment. Only loans are read here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.whatsapp import WhatsappAccesoCliente

A = WhatsappAccesoCliente
_ZONA = ZoneInfo(BUSINESS_TIMEZONE)


@dataclass
class Span:
    """A stretch of time in which `user_id` answered for some chats of a line: those of customer `cust_id`, or with
    None every other one (`except_custs` have spans of their own). `end` is excluded; None = until taken away.
    `next`: who the unanswered chats pass to at the end, when somebody else covers them from that same day; without one
    they go back to the seller. `since`: the start of the first span of such a chain."""

    phone_id: int
    cust_id: Optional[int]
    except_custs: tuple[int, ...]
    user_id: int
    start: datetime
    end: Optional[datetime]
    since: datetime
    next: Optional["Span"] = None

    @property
    def handed_at(self) -> Optional[datetime]:
        """When the unanswered chats start to count for the next one."""
        return self.next.start if self.next is not None else self.end


def _utc(cuando: datetime) -> datetime:
    return cuando.replace(tzinfo=timezone.utc) if cuando.tzinfo is None else cuando.astimezone(timezone.utc)


def _end(loan: A) -> Optional[datetime]:
    """When it stopped. `hasta` is stored as the last second of its day: that day is still covered whole."""
    ends = [_utc(loan.revocado_at)] if loan.revocado_at is not None else []
    if loan.hasta is not None:
        ends.append(_utc(loan.hasta) + timedelta(seconds=1))
    return min(ends, default=None)


def _same_day(a: datetime, b: datetime) -> bool:
    return a.astimezone(_ZONA).date() == b.astimezone(_ZONA).date()


def _timeline(loans: Sequence[A], phone_id: int, cust_id: Optional[int], except_custs: tuple[int, ...]) -> List[Span]:
    """The spans of one group of chats, in order and without overlaps. Two loans at once: the customer's wins over the
    whole line's, then the newest (as `whatsapp_accesos.loan_for`). One taken away and given again to the same person
    that day (how a loan is changed) is one span."""
    periods = [(loan, _utc(loan.desde), _end(loan)) for loan in loans]
    periods = [(loan, start, end) for loan, start, end in periods if end is None or end > start]
    marks = sorted({t for _, start, end in periods for t in (start, end) if t is not None})
    spans: List[Span] = []
    for i, start in enumerate(marks):
        live = [loan for loan, desde, end in periods if desde <= start and (end is None or end > start)]
        if not live:
            continue
        user_id = max(live, key=lambda a: (a.cust_id is not None, _utc(a.desde), a.id)).usuario_id
        end = marks[i + 1] if i + 1 < len(marks) else None
        last = spans[-1] if spans else None
        follows = last is not None and last.end is not None and _same_day(last.end, start)
        if follows and last.user_id == user_id:
            last.end = end
            continue
        span = Span(phone_id, cust_id, except_custs, user_id, start, end, last.since if follows else start)
        if follows:
            last.next = span
        spans.append(span)
    return spans


def spans(db: Session, since: datetime, until: datetime) -> List[Span]:
    """Every span that touches [`since`, `until`). A handful of loans: nearly always none."""
    loans: Iterable[A] = db.scalars(
        select(A).where(
            A.puede_responder.is_(True),
            A.desde < until,
            or_(A.hasta.is_(None), A.hasta >= since - timedelta(seconds=1)),
            or_(A.revocado_at.is_(None), A.revocado_at >= since),
        )
    )
    by_line: dict[int, List[A]] = {}
    for loan in loans:
        by_line.setdefault(loan.phone_id, []).append(loan)
    found: List[Span] = []
    for phone_id, own in by_line.items():
        custs = tuple(sorted({a.cust_id for a in own if a.cust_id is not None}))
        for cust_id in custs:
            found += _timeline([a for a in own if a.cust_id in (None, cust_id)], phone_id, cust_id, ())
        found += _timeline([a for a in own if a.cust_id is None], phone_id, None, custs)
    return found
