"""`app.scripts._single_run`: real processes that share a script."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
SCRIPT = """
import sys, time
sys.path.insert(0, {backend!r})
from app.scripts._single_run import single_run
with single_run(__file__, wait_seconds=float(sys.argv[1]), poll_seconds=0.02):
    with open("log", "a") as log: log.write("in ")
    time.sleep(float(sys.argv[2]))
    with open("log", "a") as log: log.write("out ")
"""


@pytest.fixture
def start(tmp_path):
    path = tmp_path / "job.py"
    path.write_text(SCRIPT.format(backend=str(BACKEND)))
    path.chmod(0o444)  # a user that cannot write the script takes the lock too
    started = []

    def run(wait: float, hold: float, script: str = "job.py") -> subprocess.Popen:
        process = subprocess.Popen(
            [sys.executable, str(tmp_path / script), str(wait), str(hold)],
            cwd=tmp_path,
            stderr=subprocess.PIPE,
            text=True,
        )
        started.append(process)
        return process

    yield run
    for process in started:
        process.kill()
        process.wait()


def test_scripts_of_one_group_never_run_at_once(start, tmp_path) -> None:
    """Two scripts that insert into the same table: the second one waits, as a second copy would."""
    script = (tmp_path / "job.py").read_text()
    for name in ("daily.py", "incremental.py"):
        (tmp_path / name).write_text(script.replace("(__file__, ", '(__file__, group="metrics", '))
    first = start(10, 0.5, "daily.py")
    wait_for(tmp_path / "log", "in")
    second = start(10, 0, "incremental.py")
    assert (first.wait(10), second.wait(10)) == (0, 0)
    assert (tmp_path / "log").read_text() == "in out in out "


def wait_for(path: Path, text: str) -> None:
    limit = time.monotonic() + 10
    while not path.exists() or text not in path.read_text():
        assert time.monotonic() < limit
        time.sleep(0.02)


def test_the_second_copy_waits_and_then_runs(start, tmp_path) -> None:
    first = start(10, 0.5)
    wait_for(tmp_path / "log", "in")
    second = start(10, 0)
    assert (first.wait(10), second.wait(10)) == (0, 0)
    assert (tmp_path / "log").read_text() == "in out in out "


def test_a_copy_that_waits_too_long_says_it_did_not_run(start, tmp_path) -> None:
    start(10, 30)
    wait_for(tmp_path / "log", "in")
    second = start(0.2, 0)
    assert second.wait(10) == 75
    assert "no corrió" in second.stderr.read()
    assert (tmp_path / "log").read_text() == "in "


def test_a_deploy_that_replaces_the_script_does_not_let_two_copies_in(start, tmp_path) -> None:
    first = start(10, 0.5)
    wait_for(tmp_path / "log", "in")
    script = tmp_path / "job.py"
    (tmp_path / "new.py").write_text(script.read_text())
    (tmp_path / "new.py").replace(script)  # as git does: another file under the same name

    second = start(10, 0)

    assert (first.wait(10), second.wait(10)) == (0, 0)
    assert (tmp_path / "log").read_text() == "in out in out "


def test_a_killed_run_frees_the_lock(start, tmp_path) -> None:
    first = start(10, 30)
    wait_for(tmp_path / "log", "in")
    first.kill()
    first.wait()
    assert start(5, 0).wait(10) == 0
