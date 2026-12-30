"""`ml_claims.read`: reads whole, into `rma_claims_ml`, every ML claim ml-webhook gets a notice of. No cron.

Before, a claim was stored only when someone opened it in Traza or Reclamos. It uses the same reading as those screens
(`seriales_claims._enrich_claim_via_http`), so there is one reader and one table.

Pace: each claim takes up to 9 calls to ML, through ml-webhook's proxy, which spaces every call of the company 150 ms
apart (6.6 per second). One claim at a time and `PER_RUN` per minute is at most 90 calls a minute: under a quarter of
that.

A claim ML does not answer, or whose return (or the return's review) it does not answer, is asked again after 5
minutes, then doubling up to once a day, for ever, or as soon as there is a newer notice (owner, 30/12: if the datum
ever appears it has to be stored). What did come is stored. It is no failure of the job: `waiting_retry` and
`return_unanswered` count them.

When ML says "too many requests" the run stops there and the next one waits `SLOW_DOWN`.

The room a run has left goes to closed claims stored without their return (`pending.closed_without_return`): one or
two calls each, only for the return. When ML says there is none, it is asked again after a day, then doubling up to
once a week, for ever (`no_return`). If it is its review that is not answered, nothing is stored until it is.

The job fails only when ML is down: `STOP_AFTER` different claims failed since ML last answered one, and neither does
it answer the last claim read whole. Then the waits go up to an hour at most, and end when ML answers again.
`STOP_AFTER` failures end a run.

The waits live in memory: a restart only tries them again.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Any, Callable, Optional

from app.core import database
from app.core.config import settings
from app.models.rma_claim_ml import RmaClaimML
from app.routers import seriales_claims
from app.routers.seriales_shared import ClaimML
from app.services.ml_claims import pending
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

PER_RUN = 10
STOP_AFTER = 3
WHOLE, UNANSWERED, NO_RETURN, FAILED = "whole", "unanswered", "no_return", "failed"
RETRY_BASE = timedelta(minutes=5)
RETRY_CAP = timedelta(days=1)
OUTAGE_CAP = timedelta(hours=1)
SLOW_DOWN = timedelta(minutes=5)


class Waits:
    """Claims to ask for again later: each time in a row doubles the wait, up to a cap. A newer notice ends it."""

    def __init__(self, base: timedelta = RETRY_BASE, cap: timedelta = RETRY_CAP) -> None:
        self._base, self.cap = base, cap
        self._last: dict[int, tuple[int, datetime]] = {}  # claim -> times in a row, when the last reading began

    def __len__(self) -> int:
        return len(self._last)

    def add(self, claim_id: int, now: datetime, noticed_at: Optional[datetime]) -> int:
        times, last = self._last.get(claim_id, (0, now))
        times = 1 if noticed_at is not None and noticed_at > last else times + 1
        self._last[claim_id] = (times, now)
        return times

    def drop(self, claim_id: int) -> None:
        self._last.pop(claim_id, None)

    def keep_only(self, due: set[int]) -> None:
        self._last = {claim_id: last for claim_id, last in self._last.items() if claim_id in due}

    def over(self, claim_id: int, now: datetime, noticed_at: Optional[datetime]) -> bool:
        if claim_id not in self._last:
            return True
        times, last = self._last[claim_id]
        wait = min(self._base * 2 ** min(times - 1, 20), self.cap)
        return now >= last + wait or (noticed_at is not None and noticed_at > last)


def _read(claim_id: int) -> Optional[ClaimML]:
    return seriales_claims._enrich_claim_via_http(str(claim_id))


def _complete(claim_id: int) -> Optional[bool]:
    return seriales_claims.complete_missing_return(claim_id)


class MlClaimsReadHandler:
    name = "ml_claims.read"
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=1)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 240

    def __init__(
        self,
        *,
        read: Callable[[int], Optional[ClaimML]] = _read,
        complete: Callable[[int], Optional[bool]] = _complete,
        engine: Optional[Callable[[], Any]] = None,
        session_factory: Optional[Callable[[], Any]] = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._read = read
        self._complete = complete
        self._engine = engine or (lambda: database.get_mlwebhook_engine())
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._now = now
        self._notices = pending.Notices()
        self._failing: set[int] = set()  # the claims that failed since ML last answered one, across runs
        self._down = False  # ML answers nothing, across runs
        self._slowed_at: Optional[datetime] = None  # the reading in which ML asked to slow down
        self._failed = Waits()
        self._unanswered = Waits()  # ML answered the claim but not its return, or the return's review
        self._no_return = Waits(
            timedelta(days=1), timedelta(days=7)
        )  # closed claims whose return ML says does not exist

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.ML_WEBHOOK_DB_URL:
            return JobResult(success=True, detail={"skipped": "ml_webhook_not_configured"})
        if self._slowed_at is not None and self._now() < self._slowed_at + SLOW_DOWN:
            detail = {"skipped": "ml_asked_to_slow_down"}
            return JobResult(success=not self._down, detail=detail, error=self._outage() if self._down else None)
        self._slowed_at = None
        noticed = self._notices.read(self._engine(), settings.ML_CLAIMS_READ_SINCE)
        with self._session_factory() as db:
            due = pending.due(db, noticed, self._now())
            closed = pending.closed_without_return(db, but=set(due))
        due += closed
        only_return = set(closed)
        self._failing.intersection_update(due)
        if self._down and len(self._failing) < STOP_AFTER:  # they were read from a screen
            self._ml_answers()
        waits = (self._failed, self._unanswered, self._no_return)
        for wait in waits:
            wait.keep_only(set(due))
        self._failed.cap = self._unanswered.cap = OUTAGE_CAP if self._down else RETRY_CAP
        now = self._now()
        ready = [claim_id for claim_id in due if all(wait.over(claim_id, now, noticed.get(claim_id)) for wait in waits)]
        read, failed = 0, 0
        for claim_id in ready[:PER_RUN]:
            if ctx.stop_requested() or self._now() >= ctx.deadline or failed >= STOP_AFTER:
                break
            started = self._now()  # a notice that comes while it is read is newer than this reading
            if self._slowed_at is not None:
                break
            outcome = self._read_return(claim_id) if claim_id in only_return else self._read_whole(claim_id)
            if seriales_claims.ml_asked_to_slow_down(started):
                logger.warning("[ml_claims.read] ML asked to slow down")
                self._slowed_at = started
            if outcome is FAILED:
                times = self._failed.add(claim_id, started, noticed.get(claim_id))
                logger.warning("[ml_claims.read] claim %s not read, %s in a row", claim_id, times)
                self._failing.add(claim_id)
                failed += 1
                continue
            self._ml_answers()
            self._failed.drop(claim_id)
            if outcome is WHOLE:
                self._unanswered.drop(claim_id)
                self._no_return.drop(claim_id)
                read += 1
            elif outcome is NO_RETURN:
                self._unanswered.drop(claim_id)
                self._no_return.add(claim_id, started, noticed.get(claim_id))
            else:
                times = self._unanswered.add(claim_id, started, noticed.get(claim_id))
                logger.warning("[ml_claims.read] the return of claim %s unanswered, %s in a row", claim_id, times)
        in_doubt = len(self._failing) >= STOP_AFTER and (failed or not self._down)
        if in_doubt and self._slowed_at is not None:  # nothing answered since, and it is no time to ask for more
            self._down = True
        elif in_doubt and not ctx.stop_requested() and self._now() < ctx.deadline:  # if not now, in the next run
            started = self._now()
            if self._answers_another(set(due)):  # those claims are the ones without an answer, not ML
                self._ml_answers()
            else:
                self._down = True
            if seriales_claims.ml_asked_to_slow_down(started):
                self._slowed_at = started
        detail = {
            "due": len(due),
            "waiting_retry": len(due) - len(ready),
            "read": read,
            "failed": failed,
            "return_unanswered": len(self._unanswered),
            "no_return": len(self._no_return),
            "slowed_down": self._slowed_at is not None,
        }
        if not self._down:
            return JobResult(success=True, detail=detail)
        return JobResult(success=False, detail=detail, error=self._outage())

    def _outage(self) -> str:
        return f"{len(self._failing)} claims not read, none answered since"

    def _ml_answers(self) -> None:
        if self._down:
            self._down = False
            self._failed = Waits()  # what failed then says nothing of each claim: ask for all of them again
        self._failing.clear()

    def _answers_another(self, due: set[int]) -> bool:
        with self._session_factory() as db:
            claim_id = pending.last_read(db, due)
        return claim_id is not None and self._read_whole(claim_id) is not FAILED

    def _read_return(self, claim_id: int) -> str:
        try:
            stored = self._complete(claim_id)
        except Exception as exc:  # noqa: BLE001 -- one claim never stops the others
            logger.warning("[ml_claims.read] return of claim %s: %s", claim_id, type(exc).__name__)
            return FAILED
        return FAILED if stored is None else WHOLE if stored else NO_RETURN

    def _read_whole(self, claim_id: int) -> str:
        """Reads it and looks at what was stored: the reader says nothing when ML or the saving fails."""
        try:
            before = self._read_at(claim_id)
            claim = self._read(claim_id)
            after = self._read_at(claim_id)
        except Exception as exc:  # noqa: BLE001 -- one claim never stops the others
            logger.warning("[ml_claims.read] claim %s: %s", claim_id, type(exc).__name__)
            return FAILED
        if after is not None and after not in (before, pending.TO_BE_READ):
            return WHOLE
        return UNANSWERED if claim is not None and claim.return_unanswered else FAILED

    def _read_at(self, claim_id: int) -> Optional[datetime]:
        with self._session_factory() as db:
            return db.query(RmaClaimML.read_at).filter(RmaClaimML.claim_id == claim_id).scalar()


reader = MlClaimsReadHandler()
