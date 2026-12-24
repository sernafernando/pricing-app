"""No scheduled job gets lost: `SCHEDULED_JOBS` against the server's real cron lines.

`server_cron_lines_2026_12_23.txt` has the lines this worker replaces, as they were on the server (UTC hours, log
redirections removed). A job that is missing, or whose schedule, command or priority changed, fails here.
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.scripts import _single_run
from app.workers.scheduled.jobs import BACKEND_DIR, ML_WEBHOOK_DIR, SCHEDULED_JOBS, ScheduledJob
from app.workers.scheduled.schedule import Schedule
from app.workers.scheduling import ARGENTINA_TZ

LINES = Path(__file__).with_name("server_cron_lines_2026_12_23.txt").read_text(encoding="utf-8").splitlines()
RETIRED_FROM = next(number for number, line in enumerate(LINES) if line.startswith("# Retired"))
CRON_LINES = [line for line in LINES[:RETIRED_FROM] if line and not line.startswith("#")]
RETIRED_LINES = [line for line in LINES[RETIRED_FROM:] if line and not line.startswith("#")]
LOW_PRIORITY = "nice -n 15 ionice -c2 -n7 "
# Approved by the owner on 2026-12-23; no cron line ran them.
NEW_JOBS = {"stock_por_deposito", "shipping_costs"}
JOBS_OF_CRON = [job for job in SCHEDULED_JOBS if job.name not in NEW_JOBS]
JOBS_OF_THIS_REPO = [job for job in SCHEDULED_JOBS if job.cwd == str(BACKEND_DIR)]


def cron_job(line: str) -> tuple[str, str]:
    """(schedule as written, in UTC; command without `cd`, `flock` and paths)."""
    fields = line.split(" ", 5)
    command = re.sub(r'^flock -n \S+ -c "(.*)"$', r"\1", fields[5])
    command = re.sub(r"^cd \S+ && ", "", command)
    command = re.sub(r"\S*venv/bin/python", "python", command)
    command = re.sub(r"\$\(date -d '(\d+) days ago' \+\\%Y-\\%m-\\%d\)", r"{days_ago:\1}", command)
    return " ".join(fields[:5]), command.replace("/srv/apps/pricing-app/backend/", "")


def our_command(job: ScheduledJob) -> str:
    command = " ".join(job.command).replace(f"{ML_WEBHOOK_DIR}/venv/bin/python", "python")
    return command.replace(sys.executable, "python").replace(f"{BACKEND_DIR}/", "")


def slots(expression: str, *, utc: bool) -> set[datetime]:
    """Every slot of two weeks, in Argentina time (UTC-3 all year)."""
    schedule, found = Schedule(expression), set()
    moment, start = datetime(2027, 1, 18, tzinfo=ARGENTINA_TZ), datetime(2027, 1, 4, tzinfo=ARGENTINA_TZ)
    shift = timedelta(hours=3) if utc else timedelta(0)  # read a UTC line on the same clock, then move it
    while (slot := schedule.latest(after=start + shift, until=moment + shift)) is not None:
        found.add(slot - shift)
        moment = slot - shift - timedelta(minutes=1)
    return found


def test_the_list_has_every_line_and_the_two_new_jobs() -> None:
    assert len(CRON_LINES) == 16 + 27 + 10
    assert {job.name for job in SCHEDULED_JOBS} >= NEW_JOBS
    assert len(SCHEDULED_JOBS) == 16 + 27 + 10 + 2


def test_the_retired_line_has_no_job_and_its_replacement_does() -> None:
    (line,) = RETIRED_LINES
    commands = {our_command(job) for job in SCHEDULED_JOBS}
    assert cron_job(line)[1] == "python -m app.scripts.sync_ml_publications_incremental"
    assert cron_job(line)[1] not in commands
    assert f"{LOW_PRIORITY}python -m app.scripts.sync_ml_publications_full" in commands


def test_every_cron_line_has_its_job_and_no_job_is_extra() -> None:
    assert sorted(our_command(job) for job in JOBS_OF_CRON) == sorted(cron_job(line)[1] for line in CRON_LINES)


@pytest.mark.parametrize("line", CRON_LINES, ids=lambda line: cron_job(line)[1].removeprefix(LOW_PRIORITY)[:60])
def test_it_runs_at_the_same_minutes(line) -> None:
    schedule, command = cron_job(line)
    (job,) = [job for job in SCHEDULED_JOBS if our_command(job) == command]
    assert slots(job.schedule, utc=False) == slots(schedule, utc=True)
    folder = re.search(r"cd (\S+) && ", line)
    in_ml_webhook = folder is not None and folder[1].endswith("/ml-webhook")
    assert job.cwd == str(ML_WEBHOOK_DIR if in_ml_webhook else BACKEND_DIR)


def test_the_jobs_of_ml_webhook_run_in_the_folder_next_to_this_repo_with_their_own_python() -> None:
    assert ML_WEBHOOK_DIR == BACKEND_DIR.parent.parent / "ml-webhook"
    theirs = [job for job in SCHEDULED_JOBS if job.cwd == str(ML_WEBHOOK_DIR)]
    assert {job.name for job in theirs} == {"backfill_promotions", "pxq_tiers", "shipping_costs"}
    assert all(f"{ML_WEBHOOK_DIR}/venv/bin/python" in job.command for job in theirs)


def test_shipping_costs_go_in_small_batches_along_the_day() -> None:
    """Oldest first and only what is over 3 days old: a batch an hour covers every active publication in 4 days."""
    (job,) = [job for job in SCHEDULED_JOBS if job.name == "shipping_costs"]
    assert our_command(job).endswith("sweep_shipping_costs.py --limit 100 --min-age-hours 72 --timeout-min 25")
    assert len(slots(job.schedule, utc=False)) == 14 * 24


@pytest.mark.parametrize("job", JOBS_OF_THIS_REPO, ids=lambda job: job.name)
def test_every_job_is_runnable_and_shares_its_lock_with_cron(job) -> None:
    text = " ".join(job.command)
    script = re.search(r"((?:(?:app[./])?scripts[./])?\w+)(?:\.py)?(?: --.*)?$", text)[1].replace(".", "/")
    source = (BACKEND_DIR / f"{script}.py").read_text(encoding="utf-8")
    assert re.search(r"^ +with single_run\(__file__(, group=METRICS_LOCK)?\):$", source, re.M)
    assert job.timeout_seconds > _single_run.WAIT_SECONDS, "it would be killed while it waits for the other copy"
    assert len(job.state_name) <= 64


@pytest.mark.parametrize(
    "scripts",
    [
        ("agregar_metricas_ml_incremental", "agregar_metricas_ml_diario", "agregar_metricas_ml_local"),
        ("agregar_metricas_tplink_incremental", "agregar_metricas_tplink"),
    ],
)
def test_scripts_that_insert_the_same_sales_share_a_lock(scripts) -> None:
    """8 runs crashed on a duplicate key by 23/12: the daily one always starts in the same minute as the incremental."""
    locks = {importlib.import_module(f"app.scripts.{script}").METRICS_LOCK for script in scripts}
    sources = [(BACKEND_DIR / f"app/scripts/{script}.py").read_text(encoding="utf-8") for script in scripts]
    assert len(locks) == 1
    assert all("with single_run(__file__, group=METRICS_LOCK):" in source for source in sources)


@pytest.mark.parametrize("job", SCHEDULED_JOBS, ids=lambda job: job.name)
def test_now_and_today_are_argentine_although_the_worker_is_in_utc(job, monkeypatch) -> None:
    """The scripts ask for `datetime.now()` and `date.today()`: in UTC, "today" would change at 21:00."""
    monkeypatch.setenv("TZ", "UTC")
    code = "from datetime import datetime; print(datetime.now().astimezone().utcoffset().total_seconds() / 3600)"
    child = subprocess.run([sys.executable, "-c", code], env=dict(job.env), capture_output=True, text=True, check=True)
    assert child.stdout.strip() == "-3.0"


@pytest.mark.parametrize(
    "path", sorted({part for job in JOBS_OF_THIS_REPO for part in job.command if part.endswith(".py")})
)
def test_a_script_run_by_its_path_finds_the_app_and_takes_the_lock_before_any_work(path) -> None:
    """As the worker starts it, with only the script's own folder in the import path. It is cut when it asks for the
    lock, so nothing runs."""
    code = (
        "import runpy, socket, sys\n"
        "def stop(*_): raise SystemExit(42)\n"
        "socket.socket.bind = stop\n"
        "sys.argv = sys.argv[1:]\n"
        "sys.path[0] = sys.argv[0].rpartition('/')[0]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    child = subprocess.run([sys.executable, "-c", code, path], cwd="/", env=env, capture_output=True, text=True)
    assert child.returncode == 42, child.stderr[-500:]
