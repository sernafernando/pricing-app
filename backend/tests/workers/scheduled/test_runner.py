"""The scheduled jobs' runner: real child processes, an injected clock and an in-memory state store."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.workers.context import WorkerContext
from app.workers.scheduled.jobs import ScheduledJob
from app.workers.scheduled.runner import ScheduledJobsHandler
from app.workers.scheduling import ARGENTINA_TZ

START = datetime(2026, 12, 23, 10, 0, 30, tzinfo=ARGENTINA_TZ)


class Store:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def load(self, names: list[str]) -> dict[str, dict]:
        return {name: dict(row) for name, row in self.rows.items() if name in names}

    def save(self, name: str, detail: dict, *, at: datetime, success: bool | None) -> None:
        self.rows[name] = dict(detail)


class Bench:
    """A handler with a clock the test moves; `settle` waits for the real children."""

    def __init__(self, *jobs: ScheduledJob, store: Store | None = None, now: datetime = START) -> None:
        self.now = now
        self.store = store or Store()
        self.alerts: list[str] = []
        self.accepted = True
        self.handler = ScheduledJobsHandler(
            jobs=list(jobs), store=self.store, clock=lambda: self.now, alert=self._alert
        )

    def _alert(self, message: str) -> bool:
        self.alerts.append(message)
        return self.accepted

    def tick(self, **move: float):
        self.now += timedelta(**move)
        return self.handler.run(WorkerContext(deadline=self.now + timedelta(seconds=30)))

    def settle(self) -> None:
        limit = time.monotonic() + 15
        while self.handler.running and time.monotonic() < limit:
            time.sleep(0.02)
            self.handler.run(WorkerContext(deadline=self.now + timedelta(seconds=30)))
        assert not self.handler.running

    def run_slot(self, **move: float) -> dict:
        self.tick(**move)
        self.settle()
        return self.store.rows["cron.job"]


@pytest.fixture
def make_job(tmp_path):
    def build(code: str, *, name: str = "job", schedule: str = "*/5 * * * *", timeout: float = 20) -> ScheduledJob:
        return ScheduledJob(
            name=name,
            schedule=schedule,
            command=(sys.executable, "-c", code),
            cwd=str(tmp_path),
            timeout_seconds=timeout,
        )

    return build


def test_the_first_start_waits_for_the_next_slot(make_job) -> None:
    bench = Bench(make_job("pass"))
    bench.tick()
    assert not bench.handler.running
    row = bench.run_slot(minutes=5)
    assert row["last_result"]["success"] is True
    assert row["done_slot"] == "2026-12-23T10:05:00-03:00"


def test_a_slot_runs_once(make_job, tmp_path) -> None:
    bench = Bench(make_job("open('n','a').write('x')"))
    bench.tick()
    bench.run_slot(minutes=5)
    bench.run_slot(seconds=30)
    assert (tmp_path / "n").read_text() == "x"


def test_a_failed_run_says_why_and_is_retried_before_the_next_slot(make_job, tmp_path) -> None:
    code = "import os,sys\nif os.path.exists('ok'): sys.exit(0)\nprint('GBP no responde'); sys.exit(3)"
    bench = Bench(make_job(code, schedule="0 11 * * *"))
    bench.tick()
    row = bench.run_slot(hours=1)
    assert row["last_result"]["success"] is False
    assert row["last_result"]["exit_code"] == 3
    assert "GBP no responde" in row["last_result"]["output"]
    assert "done_slot" not in row or row["done_slot"] != "2026-12-23T11:00:00-03:00"
    (tmp_path / "ok").touch()
    assert bench.run_slot(minutes=1)["last_result"]["success"] is False  # too early
    row = bench.run_slot(minutes=5)
    assert row["last_result"]["success"] is True
    assert row["done_slot"] == "2026-12-23T11:00:00-03:00"
    assert row["failures"] == 0


def test_a_run_that_only_met_the_lock_is_not_a_good_run(make_job) -> None:
    bench = Bench(make_job("import sys; sys.exit(75)"))
    bench.tick()
    row = bench.run_slot(minutes=5)
    assert row["last_result"]["success"] is False
    assert "otra corrida" in row["last_result"]["error"]


def test_a_command_that_does_not_exist_is_a_failure_not_a_crash(make_job, tmp_path) -> None:
    job = ScheduledJob(
        name="job", schedule="*/5 * * * *", command=("/no/such/python",), cwd=str(tmp_path), timeout_seconds=5
    )
    bench = Bench(job)
    bench.tick()
    assert "No such file" in bench.run_slot(minutes=5)["last_result"]["error"]


def test_a_run_past_its_time_is_killed_with_its_children(make_job, tmp_path) -> None:
    code = (
        "import subprocess,sys,time\n"
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
        "open('child','w').write(str(p.pid)); time.sleep(60)"
    )
    bench = Bench(make_job(code, timeout=60))
    bench.tick()
    bench.tick(minutes=5)
    limit = time.monotonic() + 10
    while not (tmp_path / "child").exists() or not (tmp_path / "child").read_text():
        assert time.monotonic() < limit
        time.sleep(0.02)
    row = bench.run_slot(seconds=61)
    assert row["last_result"]["success"] is False
    assert "60" in row["last_result"]["error"]
    pid = int((tmp_path / "child").read_text())
    time.sleep(0.2)
    status = Path(f"/proc/{pid}/stat")
    assert not status.exists() or status.read_text().split()[2] == "Z"


def test_a_job_never_runs_twice_at_once_and_the_missed_slot_runs_after(make_job, tmp_path) -> None:
    code = "import os,time\nopen('n','a').write('x')\nwhile not os.path.exists('go'): time.sleep(0.02)"
    bench = Bench(make_job(code, timeout=9999))
    bench.tick()
    bench.tick(minutes=5)
    bench.tick(minutes=5)
    bench.tick(minutes=5)
    assert len(bench.handler.running) == 1
    (tmp_path / "go").touch()
    bench.settle()
    assert (tmp_path / "n").read_text() == "xx"
    assert bench.store.rows["cron.job"]["done_slot"] == "2026-12-23T10:15:00-03:00"


def test_one_slow_job_does_not_delay_another(make_job) -> None:
    bench = Bench(make_job("import time; time.sleep(30)", name="slow"), make_job("pass", name="job"))
    bench.tick()
    bench.tick(minutes=5)
    limit = time.monotonic() + 10
    while "last_result" not in bench.store.rows.get("cron.job", {}) and time.monotonic() < limit:
        time.sleep(0.02)
        bench.tick()
    assert bench.store.rows["cron.job"]["last_result"]["success"] is True
    assert bench.handler.running == ["slow"]
    bench.handler.on_stop(timeout=5)


def test_a_restart_picks_up_the_slot_lost_while_it_was_down(make_job) -> None:
    job = make_job("pass", schedule="0 3 * * *")
    store = Store()
    store.rows["cron.job"] = {"done_slot": "2026-12-22T03:00:00-03:00"}
    bench = Bench(job, store=store, now=datetime(2026, 12, 23, 3, 4, tzinfo=ARGENTINA_TZ))
    row = bench.run_slot()
    assert row["done_slot"] == "2026-12-23T03:00:00-03:00"


def test_a_restart_does_not_repeat_the_slot_already_done(make_job, tmp_path) -> None:
    store = Store()
    store.rows["cron.job"] = {"done_slot": "2026-12-23T10:00:00-03:00"}
    bench = Bench(make_job("open('n','w')"), store=store)
    bench.tick()
    assert not bench.handler.running


def test_stopping_ends_the_children_and_leaves_the_slot_open(make_job) -> None:
    bench = Bench(make_job("import time; time.sleep(60)", timeout=9999))
    bench.tick()
    bench.tick(minutes=5)
    started = time.monotonic()
    bench.handler.on_stop(timeout=5)
    assert time.monotonic() - started < 5
    assert not bench.handler.running
    assert bench.store.rows["cron.job"]["done_slot"] == "2026-12-23T10:00:00-03:00"
    assert bench.alerts == []


def test_the_child_gets_the_cron_environment_and_not_the_workers(make_job, monkeypatch) -> None:
    monkeypatch.setenv("ONLY_IN_THE_WORKER", "1")
    code = "import os; print('worker' if 'ONLY_IN_THE_WORKER' in os.environ else 'clean', os.environ.get('TZ')); raise SystemExit(1)"
    job = make_job(code)
    bench = Bench(ScheduledJob(**{**job.__dict__, "env": {"TZ": "America/Argentina/Buenos_Aires"}}))
    bench.tick()
    assert "clean America/Argentina/Buenos_Aires" in bench.run_slot(minutes=5)["last_result"]["output"]


class TestAlerts:
    def test_the_owner_is_told_once_per_streak_and_once_when_it_is_back(self, make_job, tmp_path) -> None:
        code = "import os,sys\nsys.exit(0 if os.path.exists('ok') else 1)"
        bench = Bench(make_job(code))
        bench.tick()
        for _ in range(2):
            bench.run_slot(minutes=5)
        assert bench.alerts == []
        for _ in range(4):
            bench.run_slot(minutes=5)
        assert len(bench.alerts) == 1 and "job" in bench.alerts[0]
        (tmp_path / "ok").touch()
        bench.run_slot(minutes=5)
        assert len(bench.alerts) == 2 and "volvió" in bench.alerts[1]
        bench.run_slot(minutes=5)
        assert len(bench.alerts) == 2

    def test_a_message_that_was_not_taken_is_sent_again(self, make_job) -> None:
        bench = Bench(make_job("raise SystemExit(1)"))
        bench.accepted = False
        bench.tick()
        for _ in range(5):
            bench.run_slot(minutes=5)
        assert len(bench.alerts) == 2

    def test_jobs_that_fail_together_share_a_message(self, make_job) -> None:
        bench = Bench(*(make_job("raise SystemExit(1)", name=name) for name in ("job", "second", "third")))
        bench.tick()
        for _ in range(6):
            bench.run_slot(minutes=5)
        assert len(bench.alerts) <= 2
        assert all(name in "".join(bench.alerts) for name in ("job", "second", "third"))

    def test_a_streak_survives_a_restart(self, make_job) -> None:
        job, store = make_job("raise SystemExit(1)"), Store()
        first = Bench(job, store=store)
        first.tick()
        for _ in range(3):
            first.run_slot(minutes=5)
        assert len(first.alerts) == 1
        second = Bench(job, store=store, now=first.now)
        for _ in range(3):
            second.run_slot(minutes=5)
        assert second.alerts == []


def test_a_database_that_is_down_does_not_stop_the_jobs(make_job, tmp_path) -> None:
    bench = Bench(make_job("open('n','a').write('x')"))
    bench.tick()

    def broken(*_args, **_kwargs):
        raise RuntimeError("db down")

    bench.store.save = broken
    bench.tick(minutes=5)
    bench.settle()
    result = bench.tick()
    assert (tmp_path / "n").read_text() == "x"
    assert result.success is False and "db down" in result.error


def test_two_jobs_with_the_same_name_are_refused(make_job) -> None:
    with pytest.raises(ValueError):
        Bench(make_job("pass"), make_job("pass"))


def test_a_late_run_still_knows_its_slot(make_job, tmp_path) -> None:
    """A 23:45 job that runs after midnight works for the day it was scheduled for."""
    code = "import os,sys; open('n','a').write(os.environ['SCHEDULED_FOR'] + '\\n'); sys.exit(not os.path.exists('ok'))"
    bench = Bench(make_job(code, schedule="45 23 * * *"), now=datetime(2026, 12, 23, 23, 44, tzinfo=ARGENTINA_TZ))
    bench.tick()
    assert bench.run_slot(minutes=1)["last_result"]["success"] is False
    (tmp_path / "ok").touch()
    assert bench.run_slot(minutes=30)["last_result"]["success"] is True
    assert set((tmp_path / "n").read_text().split()) == {"2026-12-23T23:45:00-03:00"}


def test_the_days_ago_of_a_command_are_counted_from_the_slot() -> None:
    job = ScheduledJob("job", "10 5 * * *", ("python", "--from-date", "{days_ago:30}"), 20)
    slot = datetime(2027, 1, 15, 5, 10, tzinfo=ARGENTINA_TZ)
    assert job.command_for(slot) == ("python", "--from-date", "2026-12-16")
