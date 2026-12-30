"""Who answered for a chat, and when (owner 30/12: "no debería computarse durante ese periodo"): while a loan that
answers lasts, the chats it covers count for whoever covers them, never for the line's seller. Used by Mi día
(`crm_whatsapp_conversaciones`), which attributes each message to who had the chat at that moment."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta, timezone
from typing import List, Optional, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.whatsapp import WhatsappAccesoCliente
from app.services import whatsapp_accesos

A = WhatsappAccesoCliente
_ZONA = ZoneInfo(BUSINESS_TIMEZONE)


@dataclass(frozen=True)
class Period:
    """A stretch of a loan. `answers`: whether its person can answer. When not it covers nothing, nor does another loan
    of theirs it goes before (`whatsapp_accesos.loan_for`)."""

    loan: A
    start: datetime
    end: Optional[datetime]
    answers: bool = True


@dataclass
class Span:
    """A stretch of time in which `user_id` answered for some chats of a line: those of customer `cust_id`, or with
    None every other one (`except_custs` have spans of their own); or only chat `chat_id`, which some loan can't answer
    (`except_chats` are the line's chats like that, with spans of their own). `end` is excluded; None = until taken away.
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
    chat_id: Optional[int] = None
    except_chats: tuple[int, ...] = ()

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


def _periods(loan: A, today: datetime, unanswerable: set[int]) -> List[Period]:
    """A live loan nobody can answer now (`unanswerable`) covers until today: from then on what waits is the seller's,
    as in the inbox."""
    start, end = _utc(loan.desde), _end(loan)
    parts = [Period(loan, start, end)]
    if loan.id in unanswerable:
        parts = [Period(loan, start, today), Period(loan, max(start, today), end, answers=False)]
    return [p for p in parts if p.end is None or p.end > p.start]


def _covers(live: Sequence[Period]) -> Optional[int]:
    """Who answers with these loans at once: the customer's wins over the whole line's, then the newest. First each
    person's own, the one that decides whether they can."""
    ordered = sorted(live, key=lambda p: (p.loan.cust_id is not None, _utc(p.loan.desde), p.loan.id), reverse=True)
    decides: dict[int, Period] = {}
    for p in ordered:
        decides.setdefault(p.loan.usuario_id, p)
    return next((user_id for user_id, p in decides.items() if p.answers), None)


def _same_day(a: datetime, b: datetime) -> bool:
    return a.astimezone(_ZONA).date() == b.astimezone(_ZONA).date()


def _timeline(periods: Sequence[Period], phone_id: int, cust_id: Optional[int], **chats) -> List[Span]:
    """The spans of one group of chats, in order and without overlaps (two loans at once: `_covers`). One taken away and given again to the same person
    that day (how a loan is changed) is one span."""
    marks = sorted({t for p in periods for t in (p.start, p.end) if t is not None})
    spans: List[Span] = []
    for i, start in enumerate(marks):
        user_id = _covers([p for p in periods if p.start <= start and (p.end is None or p.end > start)])
        if user_id is None:
            continue
        end = marks[i + 1] if i + 1 < len(marks) else None
        last = spans[-1] if spans else None
        follows = last is not None and last.end is not None and _same_day(last.end, start)
        if follows and last.user_id == user_id:
            last.end = end
            continue
        since = last.since if follows else start
        span = Span(phone_id=phone_id, cust_id=cust_id, user_id=user_id, start=start, end=end, since=since, **chats)
        if follows:
            last.next = span
        spans.append(span)
    return spans


def spans(db: Session, since: datetime, until: datetime, now: Optional[datetime] = None) -> List[Span]:
    """Every span that touches [`since`, `until`]. Of the lines lent then, every loan is read, earlier and later: a chain
    may come from before (its start says which messages still wait) and go on after (a loan given again later to the
    same person did not end). A handful of loans: nearly always none."""
    now = _utc(now or datetime.now(timezone.utc))
    lines = select(A.phone_id).where(
        A.puede_responder.is_(True),
        A.desde < until,
        or_(A.hasta.is_(None), A.hasta >= since - timedelta(seconds=1)),
        or_(A.revocado_at.is_(None), A.revocado_at >= since),
    )
    loans = db.scalars(select(A).where(A.puede_responder.is_(True), A.phone_id.in_(lines))).all()
    live = [
        a for a in loans if a.revocado_at is None and (a.hasta is None or _utc(a.hasta) >= now) and _utc(a.desde) <= now
    ]
    unanswerable = {a.id for a in live} - whatsapp_accesos.answerable(db, live)
    today = datetime.combine(now.astimezone(_ZONA).date(), time.min, tzinfo=_ZONA)
    by_line: dict[int, List[Period]] = {}
    for loan in loans:
        by_line.setdefault(loan.phone_id, []).extend(_periods(loan, today, unanswerable))
    apart = whatsapp_accesos.familiar_elsewhere(db, loans)
    found: List[Span] = []
    for phone_id, own in by_line.items():
        custs = tuple(sorted({p.loan.cust_id for p in own if p.loan.cust_id is not None}))
        chats = [c for c in apart if c.phone_id == phone_id]
        ids = tuple(sorted(c.chat_id for c in chats))
        for c in chats:
            theirs = [
                replace(p, answers=p.answers and p.loan.responder_phone_id not in c.by) for p in _of(own, c.cust_id)
            ]
            found += _timeline(theirs, phone_id, c.cust_id, except_custs=(), chat_id=c.chat_id)
        for cust_id in custs:
            found += _timeline(_of(own, cust_id), phone_id, cust_id, except_custs=(), except_chats=ids)
        found += _timeline(_of(own, None), phone_id, None, except_custs=custs, except_chats=ids)
    return [t for t in found if t.start < until and (t.end is None or t.end >= since)]


def _of(periods: Sequence[Period], cust_id: Optional[int]) -> List[Period]:
    """The loans that open this customer's chats: theirs and the whole line's."""
    return [p for p in periods if p.loan.cust_id in (None, cust_id)]
