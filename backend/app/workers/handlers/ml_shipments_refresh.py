"""`ml_shipments.refresh_open`: every 2 minutes, re-reads from ML the open shipments (`ready_to_ship`) not read in the
last 5 minutes and stores them (`shipment_refresh.refresh_open_shipments`).

ML moves a shipment without touching its order (a label printed from ML, a pack split that cancels it) and its
notification can be late or missing, so a row nobody re-reads stays 'Listo para enviar' / pending label for good.
Read only (GET /shipments/{id}), bounded per pass, short sessions.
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
