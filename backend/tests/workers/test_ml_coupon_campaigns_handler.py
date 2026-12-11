"""ml-coupon-campaigns T2: the worker handler that syncs ML's seller coupon campaigns every hour (no cron)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

from app.services.ml_coupon_campaigns import sync
from app.workers.context import WorkerContext
from app.workers.handlers.ml_coupon_campaigns import CouponCampaignsHandler

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)


class _Session:
    def __enter__(self) -> "_Session":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=NOW + timedelta(minutes=5), stop_requested=lambda: False)


def _handler() -> CouponCampaignsHandler:
    return CouponCampaignsHandler(client_factory=lambda pacer: object(), session_factory=_Session, now=lambda: NOW)


def test_runs_every_hour_in_the_shared_pass() -> None:
    handler = _handler()
    assert (handler.name, handler.interval, handler.run_at_local) == (
        "ml_ads.coupon_campaigns",
        timedelta(hours=1),
        None,
    )
    assert not getattr(handler, "own_thread", False)


def test_off_with_ml_ads_disabled_and_no_call() -> None:
    with patch("app.workers.handlers.ml_coupon_campaigns.settings") as settings, patch.object(sync, "run") as run:
        settings.ML_ADS_ENABLED = False
        settings.ML_USER_ID = "111"
        result = _handler().run(_ctx())
    assert result.success is False
    run.assert_not_called()


def test_syncs_the_configured_seller_and_reports_the_counts() -> None:
    with (
        patch("app.workers.handlers.ml_coupon_campaigns.settings") as settings,
        patch.object(sync, "run", return_value=sync.SyncResult(listed=4, updated=4)) as run,
    ):
        settings.ML_ADS_ENABLED = True
        settings.ML_USER_ID = "111"
        result = _handler().run(_ctx())
    assert result.success is True
    assert result.detail == {"listed": 4, "updated": 4, "failed": 0, "stopped": None}
    assert run.call_args.kwargs["seller_id"] == 111


def test_a_failed_list_is_an_error_the_next_hour_retries() -> None:
    with (
        patch("app.workers.handlers.ml_coupon_campaigns.settings") as settings,
        patch.object(sync, "run", return_value=sync.SyncResult(stopped=sync.LIST_FAILED)),
    ):
        settings.ML_ADS_ENABLED = True
        settings.ML_USER_ID = "111"
        result = _handler().run(_ctx())
    assert result.success is False
    assert result.error == "ML did not list the seller's promotions"


def test_without_a_seller_id_it_does_not_call_ml() -> None:
    with patch("app.workers.handlers.ml_coupon_campaigns.settings") as settings, patch.object(sync, "run") as run:
        settings.ML_ADS_ENABLED = True
        settings.ML_USER_ID = None
        result = _handler().run(_ctx())
    assert (result.success, result.error) == (False, "ML_USER_ID is not set")
    run.assert_not_called()


def test_reuses_one_client_and_passes_its_deadline_and_stop_check() -> None:
    made: list = []

    def factory(pacer: Any) -> object:
        made.append(pacer)
        return object()

    handler = CouponCampaignsHandler(client_factory=factory, session_factory=_Session, now=lambda: NOW)
    ctx = _ctx()
    with (
        patch("app.workers.handlers.ml_coupon_campaigns.settings") as settings,
        patch.object(sync, "run", return_value=sync.SyncResult()) as run,
    ):
        settings.ML_ADS_ENABLED = True
        settings.ML_USER_ID = "111"
        handler.run(ctx)
        handler.run(ctx)
    assert len(made) == 1
    assert run.call_args.kwargs["deadline"] == ctx.deadline
    assert run.call_args.kwargs["should_stop"] is ctx.stop_requested
