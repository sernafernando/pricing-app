"""Whether this process was told to stop.

uvicorn waits for the requests in progress before it runs the lifespan's shutdown, and for the work left behind an
answer already sent too (`BackgroundTasks`). A long one that can resume later asks here between two steps."""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

# A plain flag: a signal handler may interrupt a thread that holds an Event's lock.
_stopping = False


class ProcessStopping(Exception):
    """The process is stopping: leave the rest of this work for the next one."""


def is_stopping() -> bool:
    return _stopping


def raise_if_stopping() -> None:
    if _stopping:
        raise ProcessStopping


def on_stop_signal(callback: Callable[[], None]) -> Callable[[], None]:
    """Runs `callback` inside the SIGTERM/SIGINT handler, then the handler that was there: uvicorn installs its own
    before the lifespan starts. Outside the main thread (tests) nothing is installed. Returns the undo."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    previous: dict[int, Any] = {}

    def handler(signum: int, frame: Any) -> None:
        callback()
        if callable(previous[signum]):
            previous[signum](signum, frame)
        elif previous[signum] == signal.SIG_DFL:  # nobody else handles it: it still has to stop the process
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    for signum in (signal.SIGTERM, signal.SIGINT):
        previous[signum] = signal.getsignal(signum)
        signal.signal(signum, handler)

    def undo() -> None:
        for signum, anterior in previous.items():
            if signal.getsignal(signum) is handler:
                signal.signal(signum, anterior)

    return undo


def _note() -> None:
    global _stopping
    _stopping = True


@contextmanager
def noting_stop_signal() -> Iterator[None]:
    """`is_stopping` works inside this block: the API's lifespan."""
    global _stopping
    undo = on_stop_signal(_note)
    try:
        yield
    finally:
        undo()
        _stopping = False
