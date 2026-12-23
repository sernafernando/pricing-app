"""One run at a time of a script, whoever starts it: the worker, cron or a person.

    if __name__ == "__main__":
        with single_run(__file__):
            main()

The lock is an abstract Unix socket named after the script's path (Linux only): there is no lock file, so it works the
same for every user and a deploy that replaces the script does not break it, and the kernel frees it when the process
ends, however it ends. A second copy waits for the first one and then runs, so no scheduled run is lost; after
`WAIT_SECONDS` it gives up with `EXIT_LOCKED`.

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


def record_rows(step: str, failed: int, total: int) -> None:
    if failed and failed >= total * BAD_ROWS_SHARE:
        record_failure(f"{step}: {failed} de {total} filas con error")


def erp_rows(answer: object) -> list:
    """The rows of a gbp-parser answer. An ERP failure also comes as a 200, with one `error` or `raw` row: it raises."""
    if not isinstance(answer, list):
        raise ValueError(f"unexpected ERP answer: {str(answer)[:200]}")
    if len(answer) == 1 and (not isinstance(answer[0], dict) or {"error", "raw"} & answer[0].keys()):
        raise ValueError(f"the ERP answered with an error: {str(answer[0])[:200]}")
    return answer


@contextmanager
def single_run(script: str, *, wait_seconds: float = WAIT_SECONDS, poll_seconds: float = 0.5) -> Iterator[None]:
    path = Path(script).resolve()
    limit = time.monotonic() + wait_seconds
    address = f"\0pricing-{hashlib.sha256(str(path).encode()).hexdigest()}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        while True:
            try:
                lock.bind(address)
                break
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                if time.monotonic() >= limit:
                    print(f"{path.name}: otra corrida sigue en curso; esta no corrió", file=sys.stderr, flush=True)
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
