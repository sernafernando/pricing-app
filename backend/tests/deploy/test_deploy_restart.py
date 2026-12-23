"""What `deploy.sh` does around the pricing-api restart, the only moment Pricing is down: the OpenAPI document is
prepared before it, the "may not respond" notice goes out right before it, and the stop has a limit.

Diagnosis 2026-12-23: every deploy left the API down 122 s (90 s of hung stop, 32 s of start), and the group was told
"~5 min" a minute and a half before anything stopped working.
"""

from __future__ import annotations

import configparser
import subprocess

import pytest

from tests.deploy.test_deploy_build import PNPM_STUB
from tests.deploy.test_deploy_workers import DEPLOY_SCRIPT, REPO, Env

PYTHON_STUB = """#!/usr/bin/env bash
echo "python $*" >> "$STUB_DIR/calls.log"
[ -e "$STUB_DIR/state/openapi_fails" ] && { echo half > .openapi-cache.json; exit 1; }
echo fresh > .openapi-cache.json
"""

# The notifier also leaves a line in calls.log, so its order against the restart can be asserted.
NOTIFY_STUB = """#!/usr/bin/env bash
printf '%s\\n----\\n' "$1" >> "$STUB_DIR/notify.log"
echo "notify $(head -1 <<< "$1")" >> "$STUB_DIR/calls.log"
"""

BUILD_OPENAPI = "python -m app.scripts.build_openapi_cache"
RESTART = "systemctl restart pricing-api"
NOTICE = "notify Pricing App - se reinicia el backend"


class Restart(Env):
    def __init__(self, root) -> None:
        super().__init__(root)
        python = self.project / "backend" / "venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        self._write(python, PYTHON_STUB)
        self._write(self.stub / "bin" / "pnpm", PNPM_STUB)
        self._write(self.project / "scripts" / "notify-wabot.sh", NOTIFY_STUB)
        (self.project / "frontend").mkdir()
        self.cache = self.project / "backend" / ".openapi-cache.json"
        for unit in ("pricing-api", "pricing-worker", "pricing-worker-ml"):
            self.healthy(unit) if unit != "pricing-api" else self.mark("installed", unit)

    def go(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        return self.run(DEPLOY_SCRIPT, "--skip-pull", *args, extra_env={"SYSTEMD_DIR": str(self.root / "etc"), **env})


@pytest.fixture()
def env(tmp_path) -> Restart:
    return Restart(tmp_path)


class TestTheOpenapiDocument:
    def test_it_is_written_before_the_restart(self, env) -> None:
        result = env.go("--skip-build")

        assert result.returncode == 0, result.stdout + result.stderr
        calls = env.calls()
        assert calls.index(BUILD_OPENAPI) < calls.index(RESTART)
        assert env.cache.read_text().strip() == "fresh"

    def test_if_it_fails_the_deploy_goes_on_and_no_file_is_left(self, env) -> None:
        env.cache.write_text("from the last deploy")
        env.flag("openapi_fails")

        result = env.go("--skip-build")

        assert result.returncode == 0, result.stdout + result.stderr
        assert not env.cache.exists()
        assert "los workers lo generan al arrancar" in result.stdout
        assert RESTART in env.calls()
        assert env.notifications()[-1].startswith("Pricing App - deploy terminado\n")

    def test_a_file_that_cannot_be_deleted_never_stops_the_deploy(self, env) -> None:
        env.cache.mkdir()  # `rm -f` fails on a directory, for root too

        result = env.go("--skip-build")

        assert result.returncode == 0, result.stdout + result.stderr
        assert RESTART in env.calls()
        assert env.notifications()[-1].startswith("Pricing App - deploy terminado\n")

    def test_a_deploy_without_backend_does_not_touch_it(self, env) -> None:
        env.cache.write_text("from the last deploy")

        env.go("--skip-build", "--skip-backend")

        assert env.cache.read_text() == "from the last deploy"
        assert BUILD_OPENAPI not in env.calls()


class TestTheNotice:
    def test_it_goes_out_after_everything_slow_and_right_before_the_restart(self, env) -> None:
        result = env.go()

        assert result.returncode == 0, result.stdout + result.stderr
        calls = env.calls()
        assert calls[calls.index(RESTART) - 1] == NOTICE or calls[calls.index(RESTART) - 2] == NOTICE  # `sudo` logs too
        assert calls.index(BUILD_OPENAPI) < calls.index(NOTICE)
        first, last = env.notifications()
        assert "puede quedar sin responder" in first and "~2 min" in first
        assert last.startswith("Pricing App - deploy terminado\n")

    def test_the_estimate_can_be_changed(self, env) -> None:
        env.go("--skip-build", RESTART_ETA_MIN="3")
        assert "~3 min" in env.notifications()[0]

    def test_a_failure_before_the_restart_never_says_the_app_goes_down(self, env) -> None:
        env.flag("build_oom")

        result = env.go()

        assert result.returncode != 0
        (only,) = env.notifications()
        assert only.startswith("Pricing App - EL DEPLOY FALLÓ")
        assert RESTART not in env.calls()

    def test_a_frontend_only_deploy_is_announced_at_the_start_as_before(self, env) -> None:
        env.go("--skip-backend")
        first = env.notifications()[0]
        assert first.startswith("Pricing App - arranca el deploy")
        assert "Solo se actualiza el frontend, el backend no se reinicia." in first
        assert "~5 min" in first


def test_the_deploy_says_how_long_the_stop_can_take_before_waiting_for_it(env) -> None:
    """The owner took the silent wait for a hang and pressed Ctrl+C (23/12)."""
    result = env.go("--skip-build")
    out = result.stdout + result.stderr
    assert "Cerrando el proceso anterior" in out and "hasta 60 s" in out
    assert out.index("Cerrando el proceso anterior") < out.index("Proceso anterior cerrado")


def test_the_api_stop_has_a_limit_above_the_longest_write_seen() -> None:
    """systemd's default is 90 s. The slowest write that succeeded in 14 days of prod logs took under 60 s, and killing
    one half way can leave a promotion applied on Mercado Libre and not recorded here."""
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(REPO / "deploy" / "systemd" / "pricing-api.service.d" / "memory.conf", encoding="utf-8")
    assert parser["Service"]["TimeoutStopSec"] == "60"
