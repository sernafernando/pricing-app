"""Circuit breaker for MercadoLibre blocking the catalog competitor list.

Since 2026-11-23 ML answers `GET /products/{catalog_product_id}/items` with
`403 {"blocked_by": "PolicyAgent", "code": "PA_UNAUTHORIZED_RESULT_FROM_POLICIES"}`
for every product, with or without a token. Retrying cannot help, and each retry
spends the ML throttle shared with sales processing, so the first blocked answer
OPENS the breaker:

- while it is open the refresh does not ask for the list: it stores BASE data instead
  (price_to_win + the buy-box winner, `ml_catalog_competition_service._build_base_row`),
  so the worker keeps draining the queue;
- the list is asked again every `catalog_competition_refresh.ml_block_retry_hours`;
  a probe that gets competitors back CLOSES the breaker and the full list is used again;
- the panel shows when ML started blocking next to the snapshot it shows.

The state lives in `ml_pub_settings` (`catalog_competition_refresh.ml_block`), so every
process (API workers and the ML worker) sees the same breaker without a migration.
An empty object means closed. Operators can force it closed by writing `{}`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.ml_catalog_competition import MLCatalogCompetition
from app.services.ml_publications import settings_store

logger = get_logger(__name__)

BLOCK_CODE = "PA_UNAUTHORIZED_RESULT_FROM_POLICIES"
STATE_KEY = "catalog_competition_refresh.ml_block"
RETRY_KEY = "catalog_competition_refresh.ml_block_retry_hours"
UPDATED_BY = "catalog_competition_ml_block"

# How far back the first blocked answer is looked up when the breaker opens, so "since"
# is when ML started blocking, not when this code first noticed it.
SINCE_LOOKBACK = timedelta(days=30)


@dataclass(frozen=True)
class Block:
    since: datetime
    next_probe_at: datetime


def is_block_detail(detail: Optional[str]) -> bool:
    """True when a stored `error_detail` is ML's policy block."""
    return BLOCK_CODE in (detail or "")


def _parse(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _block_from(state: Any) -> Optional[Block]:
    if not isinstance(state, Mapping):
        return None
    since = _parse(state.get("since"))
    next_probe_at = _parse(state.get("next_probe_at"))
    if since is None or next_probe_at is None:
        return None
    return Block(since=since, next_probe_at=next_probe_at)


def current(session: Optional[Session] = None) -> Optional[Block]:
    """The open breaker, or None when closed (or unreadable: fail open, the fetch reports its own error)."""
    try:
        return _block_from(settings_store.get_setting(STATE_KEY, session=session).value)
    except Exception:  # noqa: BLE001 -- a breaker read must never break a refresh or a panel
        logger.warning("catalog competition ML block state unreadable; treating it as closed", exc_info=True)
        return None


def allows_call(now: datetime, session: Optional[Session] = None) -> bool:
    """True when ML may be called: closed, or open with its probe due."""
    block = current(session)
    return block is None or now >= block.next_probe_at


def _retry(session: Optional[Session]) -> timedelta:
    return timedelta(hours=settings_store.get_setting(RETRY_KEY, session=session).value)


def _first_blocked_answer(db: Session, now: datetime) -> datetime:
    """When ML started blocking: the oldest stored 403 in the lookback window (rows written
    before this breaker only kept "HTTP 403"), else `now`."""
    first = (
        db.query(MLCatalogCompetition.fecha_consulta)
        .filter(
            MLCatalogCompetition.error_detail.like("HTTP 403%"),
            MLCatalogCompetition.fecha_consulta >= now - SINCE_LOOKBACK,
        )
        .order_by(MLCatalogCompetition.fecha_consulta)
        .limit(1)
        .scalar()
    )
    if first is None:
        return now
    return first if first.tzinfo else first.replace(tzinfo=timezone.utc)


def _write(db: Session, value: dict) -> None:
    """Write the state in its own SAVEPOINT, flushed here: two processes opening the breaker at once can
    collide on the settings row, and that failure must not poison the caller's snapshot rows."""
    with db.begin_nested():
        settings_store.set_setting(STATE_KEY, value, UPDATED_BY, session=db)
        db.flush()


def record_blocked(db: Session, now: datetime) -> None:
    """ML answered with its policy block: open the breaker (logged once) or push its next probe."""
    try:
        block = current(db)
        next_probe_at = now + _retry(db)
        since = block.since if block is not None else _first_blocked_answer(db, now)
        _write(db, {"since": since.isoformat(), "next_probe_at": next_probe_at.isoformat()})
        if block is None:
            logger.warning(
                "catalog competition: MercadoLibre blocks /products/{id}/items (%s) since %s; "
                "breaker OPEN, next probe at %s",
                BLOCK_CODE,
                since.isoformat(),
                next_probe_at.isoformat(),
            )
    except Exception:  # noqa: BLE001 -- the snapshot row must still be stored
        logger.warning("catalog competition: could not record the ML block", exc_info=True)


def record_reachable(db: Session) -> None:
    """ML returned competitors: close the breaker (logged once)."""
    try:
        block = current(db)
        if block is None:
            return
        _write(db, {})
        logger.warning(
            "catalog competition: MercadoLibre returns competitors again; breaker CLOSED (blocked since %s)",
            block.since.isoformat(),
        )
    except Exception:  # noqa: BLE001
        logger.warning("catalog competition: could not close the ML block", exc_info=True)
