"""Which ML claims are due to be read: the notices ml-webhook received against what `rma_claims_ml` has.

Due, in this order:
- a claim whose last notice is newer than its last complete reading (`read_at`), or that was never read whole. The
  newest notice goes first, so what happens today never waits for a past load;
- one already read that can change with no notice of its own, once a day: an open claim, or a closed one whose return
  has not ended, or went to ML's warehouse and has no review yet (ML sends no notice of the return itself). After
  `DAILY_FOR` it is once a week, but it is never let go (owner, 30/12: the datum has to be stored if it ever appears);
- a claim that lists a return and has none stored, whatever its date, closed or not: the reader used to lose it.

Notices before `since` are not looked at: loading the past is moving that date back.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from sqlalchemy import Engine, and_, or_, text
from sqlalchemy.orm import Session

from app.models.rma_claim_ml import RmaClaimML

RECHECK_EVERY = timedelta(hours=24)
RECHECK_LATER = timedelta(days=7)
DAILY_FOR = timedelta(days=90)
ENDED_RETURNS = frozenset({"delivered", "expired", "cancelled", "failed", "closed"})

# ml-webhook's log of what ML told it. Its index on (topic, id) gives only what is new; `ml_previews` has none by date
# and would be walked whole every time.
_NOTICES = text(
    r"""
    SELECT id, substring(resource FROM '/claims/([0-9]{1,18})$')::bigint, occurred_at
    FROM ml_activity
    WHERE topic = 'post_purchase' AND id > :after
      AND resource ~ '/claims/[0-9]{1,18}$'
      AND occurred_at >= :since
    ORDER BY id
    """
)
# Two notices saved at once can become visible out of order: each read goes back this many ids (of every topic).
OVERLAP = 1000


class Notices:
    """When ML last told ml-webhook of each claim, since a date. The first read takes them all; the next ones, the new."""

    def __init__(self) -> None:
        self.heard: dict[int, datetime] = {}
        self._last_id = 0

    def read(self, engine: Engine, since: datetime) -> dict[int, datetime]:
        with engine.connect() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
            rows = conn.execute(_NOTICES, {"after": self._last_id - OVERLAP, "since": since}).all()
        for notice_id, claim_id, at in rows:
            self.heard[claim_id] = max(at, self.heard.get(claim_id, at))
            self._last_id = max(self._last_id, notice_id)
        return self.heard


def due(db: Session, noticed: dict[int, datetime], now: datetime) -> list[int]:
    """The claims to read now, the most urgent first."""
    R = RmaClaimML
    read = dict(db.query(R.claim_id, R.read_at).filter(R.read_at.isnot(None)).all())
    new = [claim_id for claim_id, at in noticed.items() if claim_id not in read or read[claim_id] < at]
    new.sort(key=lambda claim_id: noticed[claim_id], reverse=True)
    already = set(new)
    lost = db.query(R.claim_id).filter(
        or_(R.read_at.is_(None), R.read_at < now - RECHECK_EVERY),
        R.return_status.is_(None),
        or_(R.related_entities.contains(["return"]), R.related_entities.contains([{"entity_type": "return"}])),
    )
    rest = [*_to_recheck(db, now), *(claim_id for (claim_id,) in lost.order_by(R.claim_id))]
    return new + list(dict.fromkeys(claim_id for claim_id in rest if claim_id not in already))


def last_read(db: Session, but: set[int]) -> int | None:
    """The claim read whole most lately, none of `but`: ML is known to answer it."""
    R = RmaClaimML
    rows = db.query(R.claim_id).filter(R.read_at.isnot(None), R.claim_id.notin_(but))
    return rows.order_by(R.read_at.desc()).limit(1).scalar()


def _to_recheck(db: Session, now: datetime) -> Iterable[int]:
    R = RmaClaimML
    rows = (
        db.query(R.claim_id, R.status, R.return_status, R.return_data)
        .filter(R.read_at < now - RECHECK_EVERY)
        .filter(
            or_(
                R.status.is_distinct_from("closed"),
                and_(
                    R.return_status.isnot(None),
                    or_(R.created_at > now - DAILY_FOR, R.read_at < now - RECHECK_LATER),
                ),
            )
        )
        .order_by(R.read_at)
    )
    for claim_id, status, return_status, return_data in rows:
        waits_review = (return_data or {}).get("intermediate_check") and not return_data.get("reviews")
        if status != "closed" or return_status not in ENDED_RETURNS or waits_review:
            yield claim_id
