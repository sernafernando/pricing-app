"""Stops the database work of a request whose client already left.

A page that asks again on every filter click drops the previous request, but a sync endpoint never learns it: its
queries went on to the end, so a few quick clicks left a dozen heavy requests running at once and each took minutes
(prod 29/12, Métricas). `stop_when_client_leaves` is a route dependency for heavy READ endpoints: when the client goes
away, the running statement is cancelled and no other one starts; the request ends as 499 (nginx's "client closed
request"), read by nobody. Never on an endpoint that writes: its work must not be cut halfway."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, AsyncIterator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.database import get_db

logger = logging.getLogger(__name__)

CLIENT_CLOSED_REQUEST = 499
CANCEL_AGAIN_SECONDS = 0.25


class ClientLeft(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=CLIENT_CLOSED_REQUEST, detail="El cliente cerró el pedido")


class _Work:
    """The statements of one request's session. `_lock` makes "is a statement running" and its cancellation one step:
    a cancel sent between statements, or once the connection is back in the pool, would hit somebody else's query."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: Optional[Any] = None
        self.left = False

    def watch(self, connection: Any) -> None:
        event.listen(connection, "before_cursor_execute", self._before)
        event.listen(connection, "after_cursor_execute", self._after)

    def _before(self, conn: Any, *_: Any) -> None:
        with self._lock:
            if self.left:
                raise ClientLeft()
            self._running = conn.connection.dbapi_connection

    def _after(self, *_: Any) -> None:
        with self._lock:
            self._running = None

    def stop(self) -> bool:
        """Cancels the running statement, and says whether there was one."""
        with self._lock:
            self.left = True
            # psycopg2's `cancel` is made to be called from another thread; SQLite (tests) has none.
            cancel = getattr(self._running, "cancel", None)
            if cancel is not None:
                cancel()
            return cancel is not None

    def finish(self) -> None:
        """No cancel from here on: the connection goes back to the pool."""
        with self._lock:
            self._running = None


async def _until_client_leaves(request: Request, work: _Work) -> None:
    # Waiting on `receive`, not polling `request.is_disconnected`: that one never sees it behind a BaseHTTPMiddleware.
    while (await request.receive())["type"] != "http.disconnect":
        pass
    try:
        # Again until it ends: a cancel that arrives just before the statement does finds nothing to cancel.
        while await asyncio.to_thread(work.stop):
            await asyncio.sleep(CANCEL_AGAIN_SECONDS)
    except Exception:
        logger.warning("Could not cancel the query of an abandoned request", exc_info=True)


async def stop_when_client_leaves(request: Request, db: Session = Depends(get_db)) -> AsyncIterator[None]:
    work = _Work()

    def after_begin(_session: Session, _transaction: Any, connection: Any) -> None:
        work.watch(connection)

    event.listen(db, "after_begin", after_begin)
    if db.in_transaction():
        work.watch(db.connection())
    watcher = asyncio.create_task(_until_client_leaves(request, work))
    try:
        yield
    except Exception as error:
        # The cancelled statement fails with the database's own error: nobody reads it and it is no failure of ours.
        if work.left:
            raise ClientLeft() from error
        raise
    finally:
        work.finish()
        watcher.cancel()
        event.remove(db, "after_begin", after_begin)
