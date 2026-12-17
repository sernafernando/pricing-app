"""Single-flight across processes with a Postgres session advisory lock that never goes through PgBouncer.

The app engine (`DATABASE_URL`) goes through PgBouncer in transaction mode, where a session advisory lock stays on
whatever server connection ran it: it leaks after a commit (into a pooled connection another client then holds) and
the unlock may land on another connection. Keeping one transaction open to pin the connection does not work either: a
connection idle in a transaction is killed by `idle_in_transaction_session_timeout` (120 s), which drops the lock
mid-run and lets a second run overlap.

`single_flight` takes the lock on a connection of its own to `DATABASE_URL_DIRECT` (no pool), commits so no
transaction stays open while the caller works, and unlocks and closes it in `finally`. Closing a no-pool connection
ends its server session, so a failure, even of the unlock, never leaves the lock held.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.core.config import settings

logger = logging.getLogger(__name__)

LOCKED = "locked"
NO_DIRECT_URL = "no_direct_url"


@contextmanager
def single_flight(key: int, *, postgres: bool = True) -> Iterator[Optional[str]]:
    """Yields None when the caller may run, else why not: `LOCKED` (another process holds `key`) or `NO_DIRECT_URL`
    (`DATABASE_URL_DIRECT` unset: no safe lock, so nothing runs). `postgres=False` (SQLite unit tests): no other
    process to exclude, always runs."""
    if not postgres:
        yield None
        return
    if not settings.DATABASE_URL_DIRECT:
        logger.error("advisory lock %s: DATABASE_URL_DIRECT is not set, not running (no safe single-flight lock)", key)
        yield NO_DIRECT_URL
        return
    engine = create_engine(settings.DATABASE_URL_DIRECT, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            taken = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar())
            conn.commit()  # no transaction stays open while the caller works
            try:
                yield None if taken else LOCKED
            finally:
                if taken:
                    try:
                        conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                        conn.commit()
                    except SQLAlchemyError as exc:
                        # The connection is gone (its server session ended, and the lock with it) or about to be
                        # closed below, which frees it: never let this replace the caller's outcome.
                        logger.warning("advisory lock %s: unlock failed, freed by closing its connection: %s", key, exc)
    finally:
        engine.dispose()
