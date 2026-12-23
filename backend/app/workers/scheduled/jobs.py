"""The list of scheduled jobs. Each one is the command of a cron line, as it was.

`tests/workers/scheduled/test_jobs_match_the_closed_list.py` compares this list with the server's real cron lines
(taken on 2026-12-23): a job that is missing or changed fails CI.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
ML_WEBHOOK_DIR = BACKEND_DIR.parents[1] / "ml-webhook"  # the other repo, next to this one on the server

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

    def command_for(self, slot: datetime) -> tuple[str, ...]:
        """The command of one slot: `{days_ago:30}` is that date, as cron's `$(date -d '30 days ago' +%Y-%m-%d)`."""
        return tuple(
            re.sub(r"\{days_ago:(\d+)\}", lambda found: f"{slot.date() - timedelta(days=int(found[1]))}", part)
            for part in self.command
        )


def _module(script: str, *arguments: str, low_priority: bool = False) -> tuple[str, ...]:
    return (*(LOW_PRIORITY if low_priority else ()), sys.executable, "-m", f"app.scripts.{script}", *arguments)


def _file(script: str, *arguments: str, folder: str = "app/scripts", low_priority: bool = False) -> tuple[str, ...]:
    path = str(BACKEND_DIR / folder / f"{script}.py")
    return (*(LOW_PRIORITY if low_priority else ()), sys.executable, path, *arguments)


def _ml_webhook(*arguments: str, low_priority: bool = False) -> tuple[str, ...]:
    """A script of ml-webhook, with that repo's own Python; its job needs `cwd=str(ML_WEBHOOK_DIR)`."""
    return (*(LOW_PRIORITY if low_priority else ()), str(ML_WEBHOOK_DIR / "venv/bin/python"), *arguments)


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
    # Metrics
    ScheduledJob("metricas_ml_incremental", "*/5 6-21 * * *", _module("agregar_metricas_ml_incremental"), 20 * _MINUTE),
    ScheduledJob("metricas_ml_diario", "*/30 6-21 * * *", _module("agregar_metricas_ml_diario"), 30 * _MINUTE),
    ScheduledJob("metricas_ml_7d", "0 4 * * *", _module("agregar_metricas_ml_local", "--days", "7"), 60 * _MINUTE),
    ScheduledJob("metricas_ml_30d", "30 3 * * 0", _module("agregar_metricas_ml_local", "--days", "30"), 90 * _MINUTE),
    ScheduledJob(
        "metricas_fuera_ml_incremental",
        "*/5 * * * *",
        _file("agregar_metricas_fuera_ml", "--minutes", "10"),
        20 * _MINUTE,
    ),
    ScheduledJob("metricas_fuera_ml_7d", "10 4 * * *", _file("agregar_metricas_fuera_ml", "--days", "7"), 60 * _MINUTE),
    ScheduledJob(
        "metricas_fuera_ml_30d", "40 3 * * 0", _file("agregar_metricas_fuera_ml", "--days", "30"), 90 * _MINUTE
    ),
    ScheduledJob(
        "metricas_tienda_nube_incremental",
        "*/5 6-21 * * *",
        _module("agregar_metricas_tienda_nube", "--minutes", "10"),
        20 * _MINUTE,
    ),
    ScheduledJob(
        "metricas_tienda_nube_7d", "20 4 * * *", _module("agregar_metricas_tienda_nube", "--days", "7"), 60 * _MINUTE
    ),
    ScheduledJob(
        "metricas_tienda_nube_30d", "50 3 * * 0", _module("agregar_metricas_tienda_nube", "--days", "30"), 90 * _MINUTE
    ),
    ScheduledJob(
        "metricas_tplink_incremental",
        "*/5 6-21 * * *",
        _file("agregar_metricas_tplink_incremental", low_priority=True),
        20 * _MINUTE,
    ),
    ScheduledJob(
        "metricas_tplink_30d",
        "10 5 * * *",
        _module("agregar_metricas_tplink", "--from-date", "{days_ago:30}", low_priority=True),
        60 * _MINUTE,
    ),
    ScheduledJob(
        "metricas_tplink_90d",
        "10 4 * * 0",
        _module("agregar_metricas_tplink", "--from-date", "{days_ago:90}", low_priority=True),
        90 * _MINUTE,
    ),
    ScheduledJob(
        "ml_cancelaciones_3d",
        "13,28,43,58 6-21 * * *",
        _module("reconciliar_ml_cancelaciones", "--lookback-days", "3", low_priority=True),
        30 * _MINUTE,
    ),
    ScheduledJob(
        "ml_cancelaciones_90d",
        "30 4 * * *",
        _module("reconciliar_ml_cancelaciones", "--lookback-days", "90", low_priority=True),
        60 * _MINUTE,
    ),
    # Orders, warehouse, serials and time clock
    ScheduledJob("pedidos_export", "*/5 * * * *", _file("sync_pedidos_export", folder="scripts"), 20 * _MINUTE),
    ScheduledJob(
        "tiendanube_orders",
        "9,24,39,54 6-21 * * *",
        _file("sync_tiendanube_orders", folder="scripts", low_priority=True),
        30 * _MINUTE,
    ),
    ScheduledJob(
        "sale_order_times",
        "6,16,26,36,46,56 6-21 * * *",
        _module("sync_sale_order_times", low_priority=True),
        45 * _MINUTE,
    ),
    ScheduledJob(
        "item_serials",
        "4,9,14,19,24,29,34,39,44,49,54,59 6-21 * * *",
        _module("sync_item_serials", "--incremental", low_priority=True),
        30 * _MINUTE,
    ),
    ScheduledJob(
        "sale_order_serials",
        "*/5 6-21 * * *",
        _module("sync_sale_order_serials", "--incremental", low_priority=True),
        30 * _MINUTE,
    ),
    ScheduledJob(
        "sale_order_serials_full",
        "40 2 * * *",
        _module("sync_sale_order_serials", "--full", low_priority=True),
        120 * _MINUTE,
    ),
    ScheduledJob(
        "item_transaction_serials",
        "45 6-21 * * *",
        _module("sync_item_transaction_serials", "--incremental", low_priority=True),
        30 * _MINUTE,
    ),
    ScheduledJob(
        "item_transaction_serials_full",
        "50 2 * * *",
        _module("sync_item_transaction_serials", "--full", low_priority=True),
        180 * _MINUTE,
    ),
    ScheduledJob("rma", "50 6-21 * * *", _module("sync_rma_all", "--incremental", low_priority=True), 45 * _MINUTE),
    ScheduledJob("rma_full", "10 3 * * *", _module("sync_rma_all", "--full", low_priority=True), 45 * _MINUTE),
    ScheduledJob(
        "hikvision_fichadas", "0 1-23/2 * * *", _module("sync_hikvision_fichadas", low_priority=True), 45 * _MINUTE
    ),
    ScheduledJob("reprogramar_envios", "45 23 * * *", _module("cron_reprogramar_envios_no_entregados"), 20 * _MINUTE),
    # Mercado Libre: publications, orders, promotions
    ScheduledJob("catalog_status", "0 6-21 * * *", _file("sync_catalog_status", folder="scripts"), 30 * _MINUTE),
    ScheduledJob(
        "ml_publications_incremental", "0 6-21 * * *", _module("sync_ml_publications_incremental"), 55 * _MINUTE
    ),
    ScheduledJob(
        "ml_publications_full", "30 3 * * *", _module("sync_ml_publications_full", low_priority=True), 180 * _MINUTE
    ),
    ScheduledJob("publication_links", "0 1,5,9,13,17,21 * * *", _module("sync_publication_links"), 30 * _MINUTE),
    ScheduledJob("ml_orders_sweep", "47 4 * * *", _module("sync_ml_orders_ops"), 120 * _MINUTE),
    ScheduledJob("ml_activity_drain", "27 4 * * *", _module("drain_ml_activity"), 60 * _MINUTE),
    ScheduledJob("promo_prices", "0 8,14,20 * * *", _module("sync_promo_prices"), 60 * _MINUTE),
    ScheduledJob("promo_refresh", "* * * * *", _module("drain_promo_refresh"), 20 * _MINUTE),
    ScheduledJob(
        "backfill_promotions",
        "40 7,13,19 * * *",
        _ml_webhook("-u", "backfill_promotions.py", low_priority=True),
        120 * _MINUTE,
        cwd=str(ML_WEBHOOK_DIR),
    ),
    ScheduledJob(
        "pxq_tiers",
        "20 4 * * *",
        _ml_webhook("sweep_pxq_tiers.py", "--min-age-hours", "20"),
        130 * _MINUTE,  # the script itself gives up after 120
        cwd=str(ML_WEBHOOK_DIR),
    ),
    ScheduledJob("clear_notis", "30 2 1,15 * *", _file("clear_notis", folder="."), 20 * _MINUTE),
    # New on 2026-12-23 (they had no cron line)
    ScheduledJob(
        "stock_por_deposito", "0 3 * * *", _module("sync_stock_por_deposito", low_priority=True), 90 * _MINUTE
    ),
    # A small batch an hour, the oldest first, so it never takes the ML calls the sales need.
    ScheduledJob(
        "shipping_costs",
        "50 * * * *",
        _ml_webhook("sweep_shipping_costs.py", "--limit", "100", "--min-age-hours", "72", "--timeout-min", "25"),
        30 * _MINUTE,
        cwd=str(ML_WEBHOOK_DIR),
    ),
)
