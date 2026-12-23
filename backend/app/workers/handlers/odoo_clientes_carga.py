"""`odoo.clientes_carga`: keeps the Odoo contacts equal to Pricing's customers (odoo-roadmap track C).

About every hour, once the first full load (`python -m app.scripts.odoo_clientes_carga --aplicar`) has turned it on;
until then it does nothing. The run of 4 a.m. in Argentina also asks Odoo whether it still has them all. It keeps away
from the nightly backups. Comparing 400,000 customers takes about a minute (measured on the test server), so it has its
own thread and its own deadline. The work, the locking and the rules are in `services/odoo/clientes_carga.py`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from app.core.constants import BUSINESS_TIMEZONE
from app.core.database import get_background_db
from app.services.odoo import clientes_carga as load
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.odoo_sync import _descripcion_error

logger = logging.getLogger(__name__)

# Argentina's time.
BACKUPS = (time(1, 45), time(3, 30))
VERIFY_HOUR = 4


class OdooClientesCargaHandler:
    """`JobHandler` for `odoo.clientes_carga`."""

    name = "odoo.clientes_carga"
    channels: tuple[str, ...] = ()
    # Under an hour: one run always falls in `VERIFY_HOUR`.
    interval: Optional[timedelta] = timedelta(minutes=50)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 900

    def __init__(self) -> None:
        self._refused: set[int] = set()

    def run(self, ctx: WorkerContext) -> JobResult:
        with get_background_db() as db:
            if not load.is_on(db):
                return JobResult(success=True, detail={"skipped": "first load not done"})

        def keep_going() -> bool:
            if datetime.now(UTC) >= ctx.deadline or ctx.stop_requested():
                return False
            with get_background_db() as db:  # turned off, or a load undone, while this ran
                return load.is_on(db)

        now = datetime.now(ZoneInfo(BUSINESS_TIMEZONE))
        if BACKUPS[0] <= now.time() < BACKUPS[1]:
            return JobResult(success=True, detail={"skipped": "backups"})
        try:
            summary = load.run(
                apply=True,
                verify=now.hour == VERIFY_HOUR,
                turns_on=False,
                keep_going=keep_going,
            )
        except load.AnotherRun:
            return JobResult(success=True, detail={"skipped": "locked"})
        except load.Interrupted as exc:
            logger.warning("%s: stopped: %s", self.name, exc)
            return JobResult(success=False, detail=exc.summary.counts(), error=str(exc))
        except OdooError as exc:
            logger.warning("%s: %s", self.name, _descripcion_error(exc))
            return JobResult(success=False, error=_descripcion_error(exc))
        except (OdooNoConfigurado, load.SuspiciousChange) as exc:
            logger.warning("%s: %s", self.name, exc)
            return JobResult(success=False, error=str(exc))
        if summary.unfinished:
            return JobResult(success=False, detail=summary.counts(), error="stopped before comparing every customer")
        # One Odoo keeps refusing is told once, and stays in the detail: every run failing would hide a real failure.
        new = summary.refused.keys() - self._refused
        self._refused = set(summary.refused)
        error = f"{len(new)} more customers refused by Odoo" if new else None
        return JobResult(success=error is None, detail=summary.counts(), error=error)


handler = OdooClientesCargaHandler()
