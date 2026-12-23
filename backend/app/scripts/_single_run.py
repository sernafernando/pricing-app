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

A step that catches its own error calls `record_failure`, and the run then ends with code 1 although the script went on.
The same functions are also called by the API: outside `single_run` recording does nothing.
"""

from __future__ import annotations

import errno
import hashlib
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

EXIT_LOCKED = 75  # EX_TEMPFAIL: nothing ran, try again later
WAIT_SECONDS = 600.0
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


def record_rows(step: str, failed: int, total: int) -> None:
    if failed and failed >= total * BAD_ROWS_SHARE:
        record_failure(f"{step}: {failed} de {total} filas con error")


@contextmanager
def single_run(
    script: str, *, group: str | None = None, wait_seconds: float = WAIT_SECONDS, poll_seconds: float = 0.5
) -> Iterator[None]:
    path = Path(script).resolve()
    lock_name = path if group is None else path.with_name(group)
    limit = time.monotonic() + wait_seconds
    address = f"\0pricing-{hashlib.sha256(str(lock_name).encode()).hexdigest()}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        while True:
            try:
                lock.bind(address)
                break
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                if time.monotonic() >= limit:
                    print(
                        f"{path.name}: otra corrida{' de ' + group if group else ''} sigue en curso; esta no corrió",
                        file=sys.stderr,
                        flush=True,
                    )
                    raise SystemExit(EXIT_LOCKED) from None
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
