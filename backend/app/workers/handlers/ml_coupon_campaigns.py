"""`ml_ads.coupon_campaigns`: copies ML's seller coupon campaigns into `ml_coupon_campaigns` every hour, no cron
(ml-coupon-campaigns S2). The Cupones tab reads the stored copy, never ML on a page load. Gated by `ML_ADS_ENABLED`
(the Cupones tab is part of ML Ads) and needs `ML_USER_ID` (the seller whose promotions are listed). One run is a
handful of calls (the list, then one detail per coupon campaign) on the shared ML pacer.
"""

from __future__ import annotations

import logging
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Optional, Tuple

from app.core import database
from app.core.config import settings
from app.services.ml_coupon_campaigns import sync
from app.services.ml_publications.ml_http import MlHttpClient
from app.services.ml_publications.pacing import Pacer
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.ml_publications import disabled_outcome, refresh

logger = logging.getLogger(__name__)

COUPON_CAMPAIGNS_HANDLER = "ml_ads.coupon_campaigns"


class CouponCampaignsHandler:
    name = COUPON_CAMPAIGNS_HANDLER
    channels: Tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(hours=1)
    run_at_local: Optional[dtime] = None

    def __init__(
        self,
        *,
        client_factory: Optional[Callable[[Pacer], Any]] = None,
        pacer: Optional[Pacer] = None,
        session_factory: Optional[Callable[[], Any]] = None,
        now: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.pacer = pacer or Pacer()
        self._client_factory = client_factory or (lambda pacer: MlHttpClient(pacer=pacer))
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._client: Optional[Any] = None  # one client for the process's runs, like the discounts handler

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.ML_ADS_ENABLED:
            return disabled_outcome()
        if not settings.ML_USER_ID:
            return JobResult(success=False, error="ML_USER_ID is not set")
        if self._client is None:
            self._client = self._client_factory(self.pacer)
        try:
            with self._session_factory() as db:
                result = sync.run(
                    db,
                    self._client,
                    seller_id=int(settings.ML_USER_ID),
                    now=self._now,
                    deadline=ctx.deadline,
                    should_stop=ctx.stop_requested,
                )
        except Exception as exc:  # noqa: BLE001 -- the worker keeps running; the next hour syncs again
            logger.exception("coupon campaigns sync failed")
            error = f"{type(exc).__name__}: {exc}"[:300]
            return JobResult(success=False, detail={"error": error}, error=error)
        detail = result.as_detail()
        if result.stopped == sync.LIST_FAILED:
            return JobResult(success=False, detail=detail, error="ML did not list the seller's promotions")
        return JobResult(success=True, detail=detail)


# One in-process ML budget with the other handlers of this worker.
coupon_campaigns = CouponCampaignsHandler(pacer=refresh.pacer)
