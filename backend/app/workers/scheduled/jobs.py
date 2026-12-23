"""The list of scheduled jobs. Each one is the command of a cron line, as it was.

`tests/workers/scheduled/test_jobs_match_the_closed_list.py` compares this list with the server's real cron lines
(taken on 2026-12-23): a job that is missing or changed fails CI.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]

# What cron gave them. The worker's own environment is not passed on: the scripts read `backend/.env` themselves.
CRON_ENV: Mapping[str, str] = {
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "TZ": "America/Argentina/Buenos_Aires",
    "PYTHONUNBUFFERED": "1",
    **{name: os.environ[name] for name in ("HOME", "LOGNAME") if name in os.environ},
}
LOW_PRIORITY = ("nice", "-n", "15", "ionice", "-c2", "-n7")


@dataclass(frozen=True)
class ScheduledJob:
    name: str
    schedule: str  # five cron fields, in Argentina time
    command: tuple[str, ...]
    timeout_seconds: float
    cwd: str = str(BACKEND_DIR)
    env: Mapping[str, str] = field(default_factory=lambda: dict(CRON_ENV))

    @property
    def state_name(self) -> str:
        """Its row in `worker_job_state`."""
        return f"cron.{self.name}"


def _module(script: str, *arguments: str, low_priority: bool = False) -> tuple[str, ...]:
    return (*(LOW_PRIORITY if low_priority else ()), sys.executable, "-m", f"app.scripts.{script}", *arguments)


def _file(script: str) -> tuple[str, ...]:
    return (sys.executable, str(BACKEND_DIR / "app" / "scripts" / f"{script}.py"))


# Each limit is well over the script's real time and over the 10 minutes it may wait for another copy (`single_run`).
_MINUTE = 60

SCHEDULED_JOBS: tuple[ScheduledJob, ...] = (
    # Every few minutes, 06-21 h
    ScheduledJob("sync_completo", "*/10 6-21 * * *", _file("sync_completo"), 60 * _MINUTE),
    ScheduledJob("sync_all_incremental", "*/5 6-21 * * *", _file("sync_all_incremental"), 60 * _MINUTE),
    ScheduledJob(
        "commercial_transactions_7d",
        "*/10 6-21 * * *",
        _module("sync_commercial_transactions_guid", "--days", "7"),
        30 * _MINUTE,
    ),
    ScheduledJob(
        "customers_incremental", "*/15 6-21 * * *", _module("sync_customers_hybrid", "--minutes", "30"), 20 * _MINUTE
    ),
    ScheduledJob("sale_orders_3d", "*/5 6-21 * * *", _module("sync_sale_orders_all", "--days", "3"), 30 * _MINUTE),
    ScheduledJob("tipo_cambio", "*/5 6-21 * * *", _module("sync_tipo_cambio", low_priority=True), 15 * _MINUTE),
    ScheduledJob(
        "purchase_orders", "*/4 6-21 * * *", _module("sync_purchase_orders_all", low_priority=True), 20 * _MINUTE
    ),
    # Twice a day
    ScheduledJob("master_tables_small", "0 8,16 * * *", _module("sync_master_tables_small"), 30 * _MINUTE),
    # Nightly
    ScheduledJob("sale_orders_30d", "0 3 * * *", _module("sync_sale_orders_all", "--days", "30"), 60 * _MINUTE),
    ScheduledJob(
        "commercial_transactions_30d",
        "5 3 * * *",
        _module("sync_commercial_transactions_guid", "--days", "30"),
        60 * _MINUTE,
    ),
    ScheduledJob("ml_items_publicados_full", "10 3 * * *", _module("sync_ml_items_publicados_full"), 60 * _MINUTE),
    ScheduledJob(
        "purchase_orders_30d",
        "10 3 * * *",
        _module("sync_purchase_orders_all", "--days", "30", low_priority=True),
        60 * _MINUTE,
    ),
    ScheduledJob("archived_orders", "15 3 * * *", _module("sync_archived_orders", low_priority=True), 30 * _MINUTE),
    # Sundays
    ScheduledJob("sale_orders_90d", "0 2 * * 0", _module("sync_sale_orders_all", "--days", "90"), 90 * _MINUTE),
    ScheduledJob(
        "commercial_transactions_90d",
        "10 2 * * 0",
        _module("sync_commercial_transactions_guid", "--days", "90"),
        60 * _MINUTE,
    ),
    ScheduledJob("customers_full", "20 2 * * 0", _module("sync_customers_hybrid"), 90 * _MINUTE),
)
