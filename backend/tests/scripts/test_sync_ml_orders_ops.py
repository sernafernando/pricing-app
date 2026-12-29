"""Tests for the cron entry point (slice 3): `main()` must be a complete
no-op while `ML_ORDERS_OPS_ENABLED` is False -- the flag gate is enforced
inside `sweep_service.run_sweep`, but this test proves the SCRIPT itself
never bypasses it (e.g. by calling something else directly)."""

from __future__ import annotations

from unittest.mock import patch

from app.core.config import settings
from app.scripts import sync_ml_orders_ops
from app.scripts._single_run import collect_failures
from app.services.ml_orders_ingestion import sweep_service


class TestFlagGate:
    def test_main_is_a_noop_when_flag_off(self, monkeypatch):
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", False)
        with patch.object(sweep_service.ml_webhook_client, "search_orders") as mock_search:
            sync_ml_orders_ops.main()
        mock_search.assert_not_called()

    def test_main_calls_run_sweep(self, monkeypatch):
        monkeypatch.setattr(settings, "ML_ORDERS_OPS_ENABLED", True)
        with patch.object(sync_ml_orders_ops, "run_sweep") as mock_run_sweep:
            mock_run_sweep.return_value = sweep_service.SweepResult(ran=True)
            sync_ml_orders_ops.main()
        mock_run_sweep.assert_called_once()


class TestCronLogSurfacesTheEscapeHatch:
    """The unenumerable counter exists so a stuck window is visible instead
    of silent. The cron log is where ops actually looks."""

    def test_unenumerable_count_is_logged(self, caplog) -> None:
        import logging

        from app.scripts import sync_ml_orders_ops
        from app.services.ml_orders_ingestion.sweep_service import SweepResult

        result = SweepResult(ran=True)
        result.windows_unenumerable = 3

        with patch.object(sync_ml_orders_ops, "run_sweep", return_value=result):
            with caplog.at_level(logging.INFO):
                sync_ml_orders_ops.main()

        assert "unenumerable=3" in caplog.text

    def test_already_running_is_not_reported_as_flag_off(self, caplog) -> None:
        import logging

        from app.scripts import sync_ml_orders_ops
        from app.services.ml_orders_ingestion.sweep_service import SweepResult

        with patch.object(
            sync_ml_orders_ops, "run_sweep", return_value=SweepResult(ran=False, error="already running")
        ):
            with caplog.at_level(logging.INFO):
                sync_ml_orders_ops.main()

        assert "flag off" not in caplog.text
        assert "already running" in caplog.text


class TestSecondPassWhenBehind:
    """The cron runs once a night: a pass that stopped on its limit left the rest for 24 h later, and a busy day kept
    the audit behind for days (15/12 and 22/12). It now gets one more pass, with its own limits, on the same run."""

    @staticmethod
    def _run(*results: sweep_service.SweepResult):
        with patch.object(sync_ml_orders_ops, "run_sweep", side_effect=results) as mock_run_sweep:
            sync_ml_orders_ops.main()
        return mock_run_sweep

    def test_a_pass_that_stopped_early_is_followed_by_one_more(self, caplog) -> None:
        import logging

        with caplog.at_level(logging.INFO):
            mock = self._run(
                sweep_service.SweepResult(ran=True, budget_exhausted=True, orders_seen=111),
                sweep_service.SweepResult(ran=True, orders_seen=222),
            )
        assert mock.call_count == 2
        assert "stopped early (fetch budget) — seen=111" in caplog.text
        assert "sweep complete — seen=222" in caplog.text

    def test_two_passes_is_the_most_a_run_makes(self) -> None:
        behind = sweep_service.SweepResult(ran=True, budget_exhausted=True)
        assert self._run(behind, behind, behind).call_count == 2

    def test_a_complete_pass_is_not_repeated(self) -> None:
        assert self._run(sweep_service.SweepResult(ran=True)).call_count == 1

    def test_a_failed_pass_is_not_repeated(self) -> None:
        failed = sweep_service.SweepResult(ran=True, budget_exhausted=True, error="proxy down")
        assert self._run(failed).call_count == 1

    def test_a_pass_that_did_not_run_is_not_repeated(self) -> None:
        assert self._run(sweep_service.SweepResult(ran=False, error="already running")).call_count == 1


class TestARunThatLeftSomethingUnreadFails:
    """29/12/2026: both passes stopped early, 29 windows were skipped, and `worker_job_state` said it ended well."""

    @staticmethod
    def _failures(*results: sweep_service.SweepResult) -> list[str]:
        with patch.object(sync_ml_orders_ops, "run_sweep", side_effect=results), collect_failures() as failures:
            sync_ml_orders_ops.main()
        return failures

    def test_both_passes_stopping_early_is_a_failure(self) -> None:
        behind = sweep_service.SweepResult(ran=True, budget_exhausted=True)
        [failure] = self._failures(behind, behind)
        assert "no llegó al final" in failure

    def test_a_second_pass_that_finishes_is_a_good_run(self) -> None:
        behind = sweep_service.SweepResult(ran=True, budget_exhausted=True)
        assert self._failures(behind, sweep_service.SweepResult(ran=True)) == []

    def test_an_hour_left_pending_is_a_failure(self, caplog) -> None:
        with caplog.at_level("INFO"):
            [failure] = self._failures(sweep_service.SweepResult(ran=True, windows_pending=2))
        assert "2" in failure and "sin leer" in failure
        assert "sweep complete" not in caplog.text

    def test_a_complete_pass_is_not_a_failure(self) -> None:
        assert self._failures(sweep_service.SweepResult(ran=True)) == []
