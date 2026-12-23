"""`scheduled_jobs.run`: starts every scheduled job at its time, as a child process, and records how it ended.

One `JobHandler` that ticks every few seconds and never waits for a job: it starts the ones that are due, collects the
ones that ended and kills the ones past their time. Rules:

- A run is good only when its command exits with 0. Code 75 (`app.scripts._single_run`) means another copy of the script,
  cron's or a manual one, kept the lock too long: nothing ran, so the slot stays open.
- A slot (one scheduled minute) is done only after a good run. A failed one is retried after 5 minutes, then each time
  twice as late up to an hour, or at the job's next slot if that comes first.
- One job never runs twice at once. The slot missed meanwhile, or while the worker was down, runs as soon as it can;
  several missed slots count as one.
- The first time a job is seen it waits for its next slot.
- State lives in `worker_job_state`, row `cron.<job>`. The owner gets a WhatsApp after 3 failed runs in a row, and another
  when the job is back; several jobs share a message.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time as time_module
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any, Protocol

from app.scripts._single_run import EXIT_LOCKED
from app.services import wabot_client
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduled.jobs import SCHEDULED_JOBS, ScheduledJob
from app.workers.scheduled.schedule import Schedule
from app.workers.scheduled.store import WorkerJobStateStore
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

FIRST_RETRY = timedelta(minutes=5)
MAX_RETRY = timedelta(hours=1)
FAILURES_TO_ALERT = 3
ALERT_EVERY = timedelta(minutes=10)  # an ERP that is down makes many jobs fail: they share a message
KILL_AFTER_SECONDS = 10.0  # from SIGTERM to SIGKILL
TAIL_LINES = 30
TAIL_LINE_CHARS = 300


class Store(Protocol):
    def load(self, names: list[str]) -> dict[str, dict[str, Any]]: ...

    def save(self, name: str, detail: dict[str, Any], *, at: datetime, success: bool | None) -> None: ...


def _alert_owner(message: str) -> bool:
    outcome = wabot_client.send_to_owner(message)
    if outcome != "sent":
        logger.error("scheduled jobs: the owner could not be told (%s): %s", outcome, message)
    return outcome == "sent"


@dataclass
class _Run:
    slot: datetime
    started: datetime
    process: subprocess.Popen[str]
    reader: threading.Thread
    tail: deque[str]
    timed_out: bool = False
    kill_at: float | None = None  # monotonic


@dataclass
class _State:
    job: ScheduledJob
    schedule: Schedule
    done_slot: datetime
    checked: datetime  # slots up to here were already looked for
    pending: datetime | None = None
    retry_at: datetime | None = None
    failures: int = 0
    good_runs: int = 0
    alerted: bool = False
    last_result: dict[str, Any] | None = None
    last_good: dict[str, Any] | None = None
    run: _Run | None = None
    unsaved: list[bool | None] = field(default_factory=list)

    def detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {
            "done_slot": self.done_slot.isoformat(),
            "failures": self.failures,
            "good_runs": self.good_runs,
            "alerted": self.alerted,
        }
        if self.last_result is not None:
            detail["last_result"] = self.last_result
        if self.last_good is not None:
            detail["last_good"] = self.last_good
        return detail


class ScheduledJobsHandler:
    """`JobHandler` for `scheduled_jobs.run`."""

    name = "scheduled_jobs.run"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(seconds=5)
    run_at_local: time | None = None

    def __init__(
        self,
        jobs: Sequence[ScheduledJob] = SCHEDULED_JOBS,
        *,
        store: Store | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        alert: Callable[[str], bool] = _alert_owner,
    ) -> None:
        if len({job.name for job in jobs}) != len(jobs):
            raise ValueError("two scheduled jobs share a name")
        self._jobs = list(jobs)
        self._schedules = {job.name: Schedule(job.schedule) for job in jobs}
        self._store = store or WorkerJobStateStore()
        self._clock = clock
        self._alert = alert
        self._states: list[_State] | None = None
        self._alert_tried_at: datetime | None = None

    @property
    def running(self) -> list[str]:
        return [state.job.name for state in self._states or () if state.run is not None]

    # -- one tick ----------------------------------------------------------
    def run(self, ctx: WorkerContext) -> JobResult:
        now = self._clock().astimezone(ARGENTINA_TZ)
        if self._states is None:
            self._states = self._load(now)
        for state in self._states:
            if state.run is not None:
                self._collect(state, now)
            self._look_for_slot(state, now)
            if state.pending and state.run is None and not (state.retry_at and now < state.retry_at):
                self._start(state, now)
        self._tell_owner(now)
        errors = self._save_all(now)
        detail = {
            "running": self.running,
            "failing": {state.job.name: state.failures for state in self._states if state.failures},
        }
        return JobResult(success=not errors, detail=detail, error="; ".join(sorted(set(errors))) or None)

    def _load(self, now: datetime) -> list[_State]:
        rows = self._store.load([job.state_name for job in self._jobs])
        states = []
        for job in self._jobs:
            schedule, row = self._schedules[job.name], rows.get(job.state_name) or {}
            if row.get("done_slot"):
                done = datetime.fromisoformat(row["done_slot"]).astimezone(ARGENTINA_TZ)
                state = _State(job=job, schedule=schedule, done_slot=done, checked=done)
                state.failures = int(row.get("failures") or 0)
                state.good_runs = int(row.get("good_runs") or 0)
                state.alerted = bool(row.get("alerted"))
                state.last_result, state.last_good = row.get("last_result"), row.get("last_good")
            else:
                done = schedule.latest(after=datetime.min.replace(tzinfo=UTC), until=now) or now
                state = _State(job=job, schedule=schedule, done_slot=done, checked=now, unsaved=[None])
            states.append(state)
        return states

    @staticmethod
    def _look_for_slot(state: _State, now: datetime) -> None:
        slot = state.schedule.latest(after=state.checked, until=now)
        state.checked = max(state.checked, now.replace(second=0, microsecond=0))
        if slot is not None:
            state.pending, state.retry_at = slot, None

    # -- one run -------------------------------------------------------------
    def _start(self, state: _State, now: datetime) -> None:
        job, slot = state.job, state.pending
        assert slot is not None
        try:
            process = subprocess.Popen(  # noqa: S603 -- fixed commands of `jobs.py`, no shell
                job.command_for(slot),
                cwd=job.cwd,
                env={**job.env, "SCHEDULED_FOR": slot.isoformat()},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,  # its own group, so its children end with it
            )
        except OSError as exc:
            self._finish(state, slot, now, now, exit_code=None, error=str(exc), output="")
            return
        tail: deque[str] = deque(maxlen=TAIL_LINES)
        reader = threading.Thread(target=self._read, args=(job.name, process, tail), daemon=True)
        reader.start()
        state.run = _Run(slot=slot, started=now, process=process, reader=reader, tail=tail)
        logger.info("%s: started (slot %s, pid %s)", job.name, slot.isoformat(), process.pid)

    @staticmethod
    def _read(name: str, process: subprocess.Popen[str], tail: deque[str]) -> None:
        """The whole output goes to the journal; the last lines also go with the result."""
        assert process.stdout is not None
        for line in process.stdout:
            if line := line.rstrip():
                logger.info("%s | %s", name, line)
                tail.append(line[:TAIL_LINE_CHARS])

    @staticmethod
    def _signal(run: _Run, signum: signal.Signals) -> None:
        try:
            os.killpg(run.process.pid, signum)
        except (ProcessLookupError, PermissionError):
            pass

    def _collect(self, state: _State, now: datetime) -> None:
        run = state.run
        assert run is not None
        exit_code = run.process.poll()
        if exit_code is None:
            if not run.timed_out and (now - run.started).total_seconds() > state.job.timeout_seconds:
                run.timed_out, run.kill_at = True, time_module.monotonic() + KILL_AFTER_SECONDS
                self._signal(run, signal.SIGTERM)
            elif run.kill_at is not None and time_module.monotonic() > run.kill_at:
                self._signal(run, signal.SIGKILL)
            return
        self._signal(run, signal.SIGKILL)  # whatever it left behind
        run.reader.join(timeout=2)
        error = None
        if run.timed_out:
            error = f"pasó su tiempo máximo ({state.job.timeout_seconds:.0f} s) y se cortó"
        elif exit_code == EXIT_LOCKED:
            error = "no corrió: otra corrida del mismo script no terminaba"
        elif exit_code != 0:
            error = f"terminó con código {exit_code}"
        state.run = None
        self._finish(state, run.slot, run.started, now, exit_code=exit_code, error=error, output="\n".join(run.tail))

    def _finish(
        self,
        state: _State,
        slot: datetime,
        started: datetime,
        now: datetime,
        *,
        exit_code: int | None,
        error: str | None,
        output: str,
    ) -> None:
        success = error is None
        result: dict[str, Any] = {
            "success": success,
            "slot": slot.isoformat(),
            "started": started.isoformat(),
            "seconds": round((now - started).total_seconds()),
            "exit_code": exit_code,
        }
        if success:
            state.done_slot, state.failures, state.good_runs = slot, 0, state.good_runs + 1
            state.last_good = result
            if state.pending == slot:
                state.pending = None
            logger.info("%s: ended well in %s s", state.job.name, result["seconds"])
        else:
            result |= {"error": error, "output": output}
            state.failures += 1
            if state.pending == slot:
                state.retry_at = now + min(FIRST_RETRY * 2 ** min(state.failures - 1, 10), MAX_RETRY)
            logger.error("%s: failed (%s in a row): %s", state.job.name, state.failures, error)
        state.last_result = result
        state.unsaved.append(success)

    # -- telling ---------------------------------------------------------------
    def _tell_owner(self, now: datetime) -> None:
        states = self._states or []
        failing = [s for s in states if s.failures >= FAILURES_TO_ALERT and not s.alerted]
        back = [s for s in states if s.alerted and s.failures == 0]
        if not failing and not back:
            return
        if self._alert_tried_at is not None and now - self._alert_tried_at < ALERT_EVERY:
            return
        self._alert_tried_at = now
        lines = []
        if failing:
            lines.append("⚠️ Pricing: tareas programadas que fallan. Se reintentan solas.")
            for state in failing:
                reason = (state.last_result or {}).get("error")
                lines.append(f"• {state.job.name}: {state.failures} veces seguidas, {reason}")
        if back:
            lines.append("✅ Pricing: volvió a andar " + ", ".join(state.job.name for state in back))
        try:
            taken = self._alert("\n".join(lines))
        except Exception:  # noqa: BLE001 -- an alert never stops the jobs
            logger.exception("scheduled jobs: the alert failed")
            taken = False
        if taken:
            for state in (*failing, *back):
                state.alerted = state.failures > 0
                state.unsaved.append(None)

    def _save_all(self, now: datetime) -> list[str]:
        """Saves what changed; what cannot be saved now is saved by a later tick."""
        errors = []
        for state in self._states or ():
            if not state.unsaved:
                continue
            outcomes = [outcome for outcome in state.unsaved if outcome is not None]
            success = None if not outcomes else any(outcomes)
            try:
                self._store.save(state.job.state_name, state.detail(), at=now, success=success)
            except Exception as exc:  # noqa: BLE001 -- the database is down: the jobs go on
                errors.append(f"{type(exc).__name__}: {exc}")
            else:
                state.unsaved.clear()
        return errors

    # -- stop --------------------------------------------------------------------
    def on_stop(self, timeout: float) -> None:
        """The worker is stopping: end the running jobs. Their slots stay open and run after the restart."""
        runs = [(state, state.run) for state in self._states or () if state.run is not None]
        for state, run in runs:
            logger.warning("%s: interrupted by the stop, it runs again after the restart", state.job.name)
            self._signal(run, signal.SIGTERM)
        limit = time_module.monotonic() + timeout / 2
        for state, run in runs:
            try:
                run.process.wait(max(0.0, limit - time_module.monotonic()))
            except subprocess.TimeoutExpired:
                pass
            self._signal(run, signal.SIGKILL)
            state.run = None
        for _state, run in runs:
            try:
                run.process.wait(1)
            except subprocess.TimeoutExpired:
                logger.error("pid %s does not end, systemd will kill it", run.process.pid)


run_scheduled_jobs = ScheduledJobsHandler()
