"""`item_taxes.sync`: brings every item's taxes (VAT) from the ERP into `tb_item_taxes`. No cron: it replaces the two
`sync_item_taxes` lines of `/etc/cron.d/pricing-app-faltantes`.

A tax change in the ERP does not move the item's last-update date, so the incremental item sync never sees it; only this
full read does. It runs at 04:00 and at minute 20 of every hour from 06 to 21, Argentina time.

In its own thread, because the full read can take minutes and must not delay `order_metrics.drain`. The thread wakes
every 5 minutes and does nothing while the last slot is done. A run that fails, or that the ERP answers with nothing,
leaves its slot open: it is reported (`success=False`, `detail.last_result`) and retried 5 minutes later, then each time
twice as late up to an hour, so an ERP that is down is not loaded further. The done slot is kept in memory: a restarted
worker syncs once more, which is harmless and picks up a slot lost while it was down.

The write is one transaction under the lock of `sync_item_taxes_full`, so the "sync IVA" button or the script never
write at the same time.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, time, timedelta
from typing import Any

from app.core.database import get_background_db
from app.services.erp_item_taxes_sync import sync_item_taxes_full
from app.workers.context import JobResult, WorkerContext
from app.workers.scheduling import ARGENTINA_TZ

logger = logging.getLogger(__name__)

# Minute 20: most of the other ERP syncs start on the hour.
SLOTS = (time(4, 0), *(time(hour, 20) for hour in range(6, 22)))


MAX_RETRY_WAIT = timedelta(hours=1)


def _now() -> datetime:
    return datetime.now(ARGENTINA_TZ)


def _last_slot(now: datetime) -> datetime | None:
    """The latest slot of today that already started; None before the first one."""
    started = [slot for slot in SLOTS if slot <= now.time()]
    return datetime.combine(now.date(), started[-1], tzinfo=ARGENTINA_TZ) if started else None


class ItemTaxesSyncHandler:
    """`JobHandler` for `item_taxes.sync`."""

    name = "item_taxes.sync"
    channels: tuple[str, ...] = ()
    interval: timedelta = timedelta(minutes=5)
    run_at_local: time | None = None
    own_thread = True
    # The time the script always gave this read.
    deadline_seconds = 600

    def __init__(self) -> None:
        self._done_slot: datetime | None = None
        self._last_run: dict[str, Any] | None = None
        self._error: str | None = None
        self._retry_wait = self.interval
        self._retry_at: datetime | None = None

    def run(self, ctx: WorkerContext) -> JobResult:
        now = _now()
        slot = _last_slot(now)
        if slot is None or slot == self._done_slot:
            return JobResult(success=True, detail={"skipped": "al día", "ultima": self._last_run})

        if self._retry_at and now < self._retry_at:
            return self._failure()  # still failing: a tick that only waits is not a success

        remaining = (ctx.deadline - datetime.now(UTC)).total_seconds()
        try:
            with get_background_db() as db:  # no connection is taken until the read has finished
                result = asyncio.run(sync_item_taxes_full(db, timeout=remaining))
        except Exception as exc:  # noqa: BLE001 -- reported and retried on the next tick, whatever it was
            result = {"error": f"{type(exc).__name__}: {exc}"}
        error = result.get("error")
        if not error and not result["insertados"]:
            error = "el ERP no devolvió impuestos; no se modificó nada"
        if error:
            logger.warning("item_taxes.sync: failed, retried in %s: %s", self._retry_wait, error)
            self._error = error
            # The tick comes `interval` after the run ENDS; the margin keeps it from missing the mark by seconds.
            self._retry_at = now + self._retry_wait - timedelta(seconds=30)
            self._retry_wait = min(self._retry_wait * 2, MAX_RETRY_WAIT)
            return self._failure()

        self._done_slot = slot
        self._retry_at, self._retry_wait = None, self.interval
        self._last_run = {"at": now.isoformat(), **result}
        logger.info("item_taxes.sync: %s", self._last_run)
        return JobResult(success=True, detail=self._last_run)

    def _failure(self) -> JobResult:
        retry_at = self._retry_at.isoformat() if self._retry_at else None
        return JobResult(success=False, error=self._error, detail={"ultima": self._last_run, "reintento": retry_at})


sync = ItemTaxesSyncHandler()
