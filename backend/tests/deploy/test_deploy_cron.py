"""The deploy installs the repo's cron files (`scripts/install-cron.sh`, called from `deploy.sh`).

2026-12-23: the hourly item-taxes sync had been merged for nine days and never ran, because nothing copied
`deploy/cron.d/*` to `/etc/cron.d` and nobody was told. The bash runs for real against scratch directories.
"""

from __future__ import annotations

import getpass
import grp
import os
import subprocess
from pathlib import Path

import pytest

from tests.deploy.test_deploy_workers import DEPLOY_SCRIPT, INSTALL_SCRIPT, REPO, Env

USER = getpass.getuser()
HEAD = "SHELL=/bin/bash\n"
OLD = f"0 7 * * * {USER} run nightly\n"
HOURLY = f"20 9-23,0 * * * {USER} run hourly\n"
MANUAL = f"5 * * * * {USER} curl -H 'Authorization: s3cr3t' localhost\n"


class Cron(Env):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.source = self.project / "deploy" / "cron.d"
        self.source.mkdir(parents=True)
        self.etc = root / "cron.d"
        self.etc.mkdir()
        self.backups = root / "backups"
        self.dest = self.etc / "jobs"

    def commit(self, text: str, name: str = "jobs") -> None:
        (self.source / name).write_text(text)

    def installed(self, text: str) -> None:
        self.dest.write_text(text)
        self.dest.chmod(0o644)

    def copies(self) -> list[Path]:
        """Copies of replaced files, without the `.last` one of what is installed."""
        return [p for p in self.backups.iterdir() if p.suffix != ".last"]

    def cron_env(self) -> dict[str, str]:
        return {
            "CRON_DIR": str(self.etc),
            "CRON_BACKUP_DIR": str(self.backups),
            "CRON_OWNER": f"{USER}:{grp.getgrgid(os.getgid()).gr_name}",
        }

    def install(self) -> subprocess.CompletedProcess:
        return self.run(self.project / "scripts" / INSTALL_SCRIPT.name, extra_env=self.cron_env())

    def deploy_cron(self, *args: str) -> subprocess.CompletedProcess:
        return self.run(DEPLOY_SCRIPT, "--skip-pull", "--skip-build", *args, extra_env=self.cron_env())


@pytest.fixture()
def env(tmp_path) -> Cron:
    return Cron(tmp_path)


def output(result: subprocess.CompletedProcess) -> str:
    return result.stdout + result.stderr


class TestInstall:
    def test_a_merged_job_that_was_not_installed_is_installed_backed_up_and_printed(self, env) -> None:
        env.commit(HEAD + OLD)
        env.installed(HEAD + OLD)
        env.commit(HEAD + OLD + HOURLY)

        result = env.install()

        assert result.returncode == 0, output(result)
        assert env.dest.read_text() == HEAD + OLD + HOURLY
        assert env.dest.stat().st_mode & 0o777 == 0o644
        (backup,) = env.copies()
        assert backup.read_text() == HEAD + OLD
        assert backup.stat().st_mode & 0o777 == 0o600  # it can hold a server-only secret
        assert f"+ {HOURLY.strip()}" in output(result)
        assert "run nightly" not in output(result)

    def test_a_file_that_is_not_on_the_server_is_installed(self, env) -> None:
        env.commit(HEAD + OLD)

        assert env.install().returncode == 0
        assert env.dest.read_text() == HEAD + OLD

    def test_an_identical_file_is_left_alone(self, env) -> None:
        env.commit(HEAD + OLD)
        env.installed(HEAD + OLD)
        before = env.dest.stat()

        result = env.install()

        assert result.returncode == 0
        assert (env.dest.stat().st_ino, env.dest.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
        assert env.copies() == []

    def test_a_wrong_mode_is_corrected_because_cron_ignores_that_file(self, env) -> None:
        env.commit(HEAD + OLD)
        env.installed(HEAD + OLD)
        env.dest.chmod(0o666)

        assert env.install().returncode == 0
        assert env.dest.stat().st_mode & 0o777 == 0o644

    def test_a_schedule_changed_in_the_repo_replaces_the_old_one(self, env) -> None:
        env.commit(HEAD + OLD)
        env.install()
        env.commit(HEAD + OLD.replace("0 7", "0 8"))

        result = env.install()

        assert env.dest.read_text() == HEAD + OLD.replace("0 7", "0 8")
        assert f"- {OLD.strip()}" in output(result)

    def test_no_temporary_file_is_left_in_cron_d(self, env) -> None:
        env.commit(HEAD + OLD)
        env.install()
        assert [p.name for p in env.etc.iterdir()] == ["jobs"]


class TestServerOnlyJobs:
    @pytest.mark.parametrize("installed_before", [True, False], ids=["with-last-copy", "first-run"])
    @pytest.mark.parametrize(
        "by_hand",
        [HEAD + OLD + MANUAL, HEAD + "# " + OLD, HEAD + OLD.replace("0 7", "0 6")],
        ids=["added", "turned-off", "rescheduled"],
    )
    def test_a_file_edited_by_hand_is_kept_and_reported_without_its_content(
        self, env, by_hand, installed_before
    ) -> None:
        env.commit(HEAD + OLD)
        if installed_before:
            env.install()
        env.installed(by_hand)
        env.commit(HEAD + OLD + HOURLY)

        result = env.install()

        assert result.returncode == 1
        assert env.dest.read_text() == by_hand
        assert "editado a mano" in output(result)
        assert f"repo: {len(by_hand.splitlines())})" in output(result)
        assert "s3cr3t" not in output(result)

    def test_a_job_deleted_by_hand_is_not_brought_back(self, env) -> None:
        env.commit(HEAD + OLD + HOURLY)
        env.install()
        env.installed(HEAD + OLD)

        assert env.install().returncode == 1
        assert env.dest.read_text() == HEAD + OLD

    def test_a_whole_file_removed_by_hand_is_not_brought_back(self, env) -> None:
        env.commit(HEAD + OLD)
        env.install()
        env.dest.unlink()

        result = env.install()

        assert result.returncode == 1
        assert not env.dest.exists()
        assert "sacado a mano" in output(result)

    def test_a_file_removed_from_the_repo_is_a_problem_because_its_jobs_still_run(self, env) -> None:
        env.commit(HEAD + OLD)
        env.install()
        (env.source / "jobs").unlink()

        result = env.install()

        assert result.returncode == 1
        assert env.dest.read_text() == HEAD + OLD
        assert "sigue corriendo" in output(result)

    def test_a_repo_file_installed_by_hand_counts_as_installed(self, env) -> None:
        env.commit(HEAD + OLD)
        env.install()
        env.commit(HEAD + OLD + HOURLY)
        env.installed(HEAD + OLD + HOURLY)
        assert env.install().returncode == 0
        env.commit(HEAD + HOURLY)

        assert env.install().returncode == 0
        assert env.dest.read_text() == HEAD + HOURLY

    def test_a_pricing_file_that_is_not_in_the_repo_is_reported_and_kept(self, env) -> None:
        env.commit(HEAD + OLD)
        other = env.etc / "pricing-app"
        other.write_text(f"5 * * * * {USER} cd {env.project} && TOKEN=s3cr3t run\n")
        (env.etc / "e2scrub_all").write_text(f"5 * * * * {USER} e2scrub\n")

        result = env.install()

        assert other.exists()
        assert "pricing-app" in output(result) and "1 jobs" in output(result)
        assert "s3cr3t" not in output(result) and "e2scrub_all" not in output(result)


class TestRefusals:
    @pytest.mark.parametrize(
        "line",
        [
            f"60 7 * * * {USER} run\n",
            f"0 24 * * * {USER} run\n",
            f"0 7 0 * * {USER} run\n",
            f"0 7 * 13 * {USER} run\n",
            f"0 7 * * 8 {USER} run\n",
            f"0 9-5 * * * {USER} run\n",
            f"*/0 7 * * * {USER} run\n",
            f"0 7 * * {USER} run\n",
            "0 7 * * * no-such-user-here run\n",
            f"0 7 * * * {USER}\n",
            f"0 7 * * * {USER} run",  # cron ignores a last line without a newline
        ],
    )
    def test_an_invalid_file_is_never_installed(self, env, line) -> None:
        env.installed(HEAD + OLD)
        env.commit(HEAD + line)

        result = env.install()

        assert result.returncode == 1
        assert env.dest.read_text() == HEAD + OLD

    def test_a_name_cron_would_ignore_is_refused(self, env) -> None:
        env.commit(HEAD + OLD, name="jobs.cron")

        assert env.install().returncode == 1
        assert list(env.etc.iterdir()) == []

    def test_a_check_that_cannot_run_is_a_failed_check(self, env) -> None:
        env.installed(HEAD + OLD)
        env.commit(HEAD + OLD + HOURLY)
        awk = env.stub / "bin" / "awk"
        awk.write_text("#!/bin/sh\nexit 127\n")
        awk.chmod(0o755)

        result = env.install()

        assert result.returncode == 1
        assert env.dest.read_text() == HEAD + OLD
        assert "no se pudo validar" in output(result)

    def test_without_a_backup_nothing_is_replaced(self, env) -> None:
        env.installed(HEAD)
        env.commit(HEAD + OLD)
        env.backups.write_text("a file where the directory should be")

        assert env.install().returncode == 1
        assert env.dest.read_text() == HEAD

    def test_one_bad_file_does_not_stop_the_others(self, env) -> None:
        env.commit("nonsense\n", name="bad")
        env.commit(HEAD + OLD)

        assert env.install().returncode == 1
        assert env.dest.read_text() == HEAD + OLD
        assert not (env.etc / "bad").exists()


class TestDeployIntegration:
    @pytest.fixture(autouse=True)
    def workers(self, env) -> None:
        env.healthy("pricing-worker")
        env.healthy("pricing-worker-ml")

    def test_the_deploy_installs_the_cron_files(self, env) -> None:
        env.commit(HEAD + OLD)

        result = env.deploy_cron()

        assert result.returncode == 0, output(result)
        assert env.dest.read_text() == HEAD + OLD

    def test_a_failed_install_never_fails_the_deploy(self, env) -> None:
        env.commit("nonsense\n")

        result = env.deploy_cron()

        assert result.returncode == 0, output(result)
        assert "Deploy completado" in result.stdout
        assert "pricing-api" in env.restarted()

    def test_a_job_that_was_not_installed_is_in_the_final_notice(self, env) -> None:
        env.commit(HEAD + OLD)
        env.commit("nonsense\n", name="broken")

        result = env.deploy_cron()

        final = env.notifications()[-1]
        assert final.startswith("Pricing App - deploy terminado CON PROBLEMAS\n")
        assert "- broken: SIN INSTALAR" in final
        assert "- jobs" not in final
        assert "broken: SIN INSTALAR" in result.stdout[result.stdout.index("Deploy completado") :] + result.stderr

    def test_the_final_notice_names_the_cron_file_next_to_a_worker_problem(self, env) -> None:
        env.commit("nonsense\n")
        env.mark("restart_fails", "pricing-worker")

        env.deploy_cron()

        final = env.notifications()[-1]
        assert final.count("deploy terminado CON PROBLEMAS") == 1
        assert "- pricing-worker" in final and "- jobs: SIN INSTALAR" in final

    def test_a_backend_that_is_down_is_told_before_the_cron_problem(self, env) -> None:
        env.commit("nonsense\n")
        env.flag("backend_down")

        self.run_with_short_health_check(env)

        final = env.notifications()[-1]
        assert final.index("Todavía NO usen la app") < final.index("- jobs: SIN INSTALAR")

    @staticmethod
    def run_with_short_health_check(env) -> None:
        extra = env.cron_env() | {"HEALTHCHECK_TIMEOUT": "1"}
        env.run(DEPLOY_SCRIPT, "--skip-pull", "--skip-build", extra_env=extra)

    def test_an_installer_that_cannot_run_is_in_the_final_notice(self, env) -> None:
        (env.project / "scripts" / INSTALL_SCRIPT.name).unlink()

        result = env.deploy_cron()

        assert result.returncode == 0, output(result)
        final = env.notifications()[-1]
        assert "CON PROBLEMAS" in final and "no se terminaron de revisar" in final

    def test_the_final_notice_never_shows_a_line_of_the_server_file(self, env) -> None:
        env.commit(HEAD + OLD)
        env.installed(HEAD + OLD + MANUAL)

        env.deploy_cron()

        assert "- jobs: SIN INSTALAR" in env.notifications()[-1]
        assert "s3cr3t" not in "".join(env.notifications())

    def test_with_every_job_installed_the_final_notice_has_no_problem(self, env) -> None:
        env.commit(HEAD + OLD)

        env.deploy_cron()

        assert env.notifications()[-1].startswith("Pricing App - deploy terminado\n")

    def test_a_frontend_only_deploy_does_not_touch_cron(self, env) -> None:
        env.commit(HEAD + OLD)

        env.deploy_cron("--skip-backend")

        assert not env.dest.exists()


def test_the_cron_files_of_the_repo_are_valid(env) -> None:
    for file in (REPO / "deploy" / "cron.d").iterdir():
        # the prod user does not exist on every test host
        env.commit(file.read_text().replace(" www-data ", f" {USER} "), name=file.name)

    result = env.install()

    assert result.returncode == 0, output(result)
    assert sorted(p.name for p in env.etc.iterdir()) == sorted(p.name for p in env.source.iterdir())
