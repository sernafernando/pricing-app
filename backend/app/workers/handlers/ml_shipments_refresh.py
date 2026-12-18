"""`ml_shipments.refresh_open`: every 2 minutes, re-reads from ML the open shipments due (a label still pending not
read in 10 minutes, the rest in 60) and stores them (`shipment_refresh.refresh_open_shipments`).

The activity drain re-reads every shipment ML notifies within seconds; this covers a notification that never came (a
label printed from ML still pending here). Read only (GET /shipments/{id}), bounded per pass, short sessions, and a
429 pauses it (`shipment_refresh.RATE_LIMIT_BACKOFF`).
"""

from __future__ import annotations

import logging
from datetime import time, timedelta
from typing import Optional, Tuple

from app.services.ml_orders_ingestion import shipment_refresh
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)


class RefreshOpenShipmentsHandler:
    """`JobHandler` for `ml_shipments.refresh_open`."""

    name = "ml_shipments.refresh_open"
    channels: Tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=2)
    run_at_local: Optional[time] = None

    def run(self, ctx: WorkerContext) -> JobResult:
        return JobResult(success=True, detail=shipment_refresh.refresh_open_shipments(deadline=ctx.deadline))


refresh_open = RefreshOpenShipmentsHandler()
