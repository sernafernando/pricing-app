"""`deploy/systemd/pricing-worker-jobs.service`: the process of the scheduled jobs (the old cron lines).

`pricing-worker.service` is the reference for everything that must not drift (user, paths, restart policy).
"""

from __future__ import annotations

import pytest

from tests.deploy.test_worker_ml_unit import BASE_UNIT, SYSTEMD, read_unit

UNIT = read_unit(SYSTEMD / "pricing-worker-jobs.service")
BASE = read_unit(BASE_UNIT)


def test_it_runs_only_the_scheduled_jobs_under_its_own_name() -> None:
    assert UNIT["Service"]["ExecStart"] == (
        BASE["Service"]["ExecStart"] + " --registry scheduled_jobs --worker-name worker-jobs"
    )


@pytest.mark.parametrize(
    "key", ["Type", "User", "Group", "WorkingDirectory", "EnvironmentFile", "Environment", "Restart", "RestartSec"]
)
def test_the_rest_is_the_main_workers(key) -> None:
    assert UNIT["Service"][key] == BASE["Service"][key]


def test_dependencies_and_install_target_match() -> None:
    assert dict(UNIT["Unit"]) | {"Description": ""} == dict(BASE["Unit"]) | {"Description": ""}
    assert UNIT["Install"]["WantedBy"] == BASE["Install"]["WantedBy"]


def test_a_stop_reaches_the_jobs_it_started() -> None:
    """Each job has its own process group: systemd's default (the whole cgroup) also ends what the worker missed."""
    assert "KillMode" not in UNIT["Service"]
