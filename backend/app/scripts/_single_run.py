"""One run at a time of a script, whoever starts it: the worker, cron or a person.

    if __name__ == "__main__":
        with single_run(__file__):
            main()

The lock is an abstract Unix socket named after the script's path (Linux only): there is no lock file, so it works the
same for every user and a deploy that replaces the script does not break it, and the kernel frees it when the process
ends, however it ends. A second copy waits for the first one and then runs, so no scheduled run is lost; after
`WAIT_SECONDS` it gives up with `EXIT_LOCKED`.

Scripts that insert the same rows pass the same `group` and exclude each other too: two of them at once both see the
row missing, both insert it, and the last one to commit loses its whole run on a duplicate key.

`write_turn` (`async_write_turn` inside the API) is the same lock around one table's writes only, for writers that are not
all scripts: the API's own loops and endpoints take it too, so they never lock the same rows in another order.

A step that catches its own error calls `record_failure`, and the run then ends with code 1 although the script went on.
The same functions are also called by the API: outside `single_run` and
`collect_failures` recording does nothing.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import socket
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

T = TypeVar("T")

EXIT_LOCKED = 75  # EX_TEMPFAIL: nothing ran, try again later
WAIT_SECONDS = 600.0
TURN_WAIT_SECONDS = 240.0  # per table, for jobs; what a person waits for passes a `TurnBudget`
BAD_ROWS_SHARE = 0.5  # a few bad rows are logged by the script; from this share up, the step failed

_failures: ContextVar[list[str] | None] = ContextVar("failures", default=None)


def record_failure(message: str) -> None:
    failures = _failures.get()
    if failures is not None:
        failures.append(message)


def recorded_failures() -> tuple[str, ...]:
    return tuple(_failures.get() or ())


def error_text(exc: BaseException) -> str:
    """An error to print or record. The text of a database error carries the row, with people's data: only its name."""
    if type(exc).__module__.startswith("sqlalchemy"):
        return type(getattr(exc, "orig", None) or exc).__name__
    return f"{type(exc).__name__}: {exc}"


def is_deadlock(exc: BaseException) -> bool:
    """Postgres aborted this transaction (40P01) to break a cycle of locks with another writer."""
    return getattr(getattr(exc, "orig", None), "pgcode", None) == "40P01"


def retry_deadlock_once(db: Session, write: Callable[[], T]) -> T:
    """`write` again, once, if it lost a deadlock. It must be safe to repeat from the start."""
    try:
        return write()
    except DBAPIError as exc:
        if not is_deadlock(exc):
            raise
        db.rollback()
        print("⚠️  choque con otra escritura (deadlock); se repite una vez", file=sys.stderr, flush=True)
    return write()


def record_rows(step: str, failed: int, total: int) -> None:
    if failed and failed >= total * BAD_ROWS_SHARE:
        record_failure(f"{step}: {failed} de {total} filas con error")


def _address(lock_name: Path) -> str:
    return f"\0pricing-{hashlib.sha256(str(lock_name).encode()).hexdigest()}"


def _bind(lock: socket.socket, address: str) -> bool:
    try:
        lock.bind(address)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        return False
    return True


def _turn_address(table: str) -> str:
    return _address(Path(__file__).resolve().with_name(f"write-turn-{table}"))


def _check_turn(table: str, limit: float) -> None:
    if time.monotonic() >= limit:
        raise TimeoutError(f"otra corrida sigue escribiendo {table}; esta no escribió")


@contextmanager
def write_turn(table: str, *, wait_seconds: float = TURN_WAIT_SECONDS, poll_seconds: float = 0.5) -> Iterator[None]:
    """One bulk writer of `table` at a time on this host. `TimeoutError` if the turn does not come."""
    limit = time.monotonic() + wait_seconds
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        while not _bind(lock, _turn_address(table)):
            _check_turn(table, limit)
            time.sleep(poll_seconds)
        yield


@dataclass
class TurnBudget:
    """How long one whole run may wait for its turns, all together. `missed`: one of them did not come."""

    seconds: float
    missed: bool = False


@asynccontextmanager
async def async_write_turn(
    table: str, *, budget: TurnBudget | None = None, wait_seconds: float | None = None, poll_seconds: float = 0.5
) -> AsyncIterator[None]:
    """`write_turn` without blocking the event loop. Ask for it with no transaction open: the wait can be long."""
    if wait_seconds is None:
        wait_seconds = TURN_WAIT_SECONDS if budget is None else budget.seconds
    limit = time.monotonic() + wait_seconds
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        try:
            while not _bind(lock, _turn_address(table)):
                _check_turn(table, limit)
                await asyncio.sleep(min(poll_seconds, max(0.0, limit - time.monotonic())))
        except TimeoutError:
            if budget is not None:
                budget.missed = True
            raise
        finally:
            if budget is not None:
                budget.seconds = max(0.0, limit - time.monotonic())
        yield


@contextmanager
def collect_failures() -> Iterator[list[str]]:
    """What `record_failure` notes meanwhile, for the API, that has no exit code to give."""
    failures: list[str] = []
    token = _failures.set(failures)
    try:
        yield failures
    finally:
        _failures.reset(token)


@contextmanager
def single_run(
    script: str, *, group: str | None = None, wait_seconds: float = WAIT_SECONDS, poll_seconds: float = 0.5
) -> Iterator[None]:
    path = Path(script).resolve()
    lock_name = path if group is None else path.with_name(group)
    limit = time.monotonic() + wait_seconds
    address = _address(lock_name)
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        while not _bind(lock, address):
            if time.monotonic() >= limit:
                print(
                    f"{path.name}: otra corrida{' de ' + group if group else ''} sigue en curso; esta no corrió",
                    file=sys.stderr,
                    flush=True,
                )
                raise SystemExit(EXIT_LOCKED)
            time.sleep(poll_seconds)
        failures: list[str] = []
        token = _failures.set(failures)
        try:
            yield
        except SystemExit as exc:
            if exc.code not in (None, 0) or not failures:
                raise
        finally:
            _failures.reset(token)
        if failures:
            print("\n".join(f"FALLÓ {failure}" for failure in failures), file=sys.stderr, flush=True)
            raise SystemExit(1)
