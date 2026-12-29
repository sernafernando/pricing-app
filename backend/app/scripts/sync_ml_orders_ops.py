"""Cron entry point for the ML orders reconciliation sweep (slice 3 of
ml-ventas-fuente-de-verdad).

Runs `sweep_service.run_sweep()`, which is itself a complete no-op (zero
HTTP calls, zero DB writes/reads) while `ML_ORDERS_OPS_ENABLED` is False --
this script adds no logic on top of that gate, so it stays a no-op too.

The cron runs it once a night. A pass that stops on its own limits leaves the
rest of the window unread, so it is followed by one more (`MAX_PASSES_PER_RUN`)
instead of waiting for the next night. A run that still leaves something unread ends as failed, and the worker runs it
again: it goes on from the last complete hour.

Run:
    python -m app.scripts.sync_ml_orders_ops
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Agregar path del backend
backend_path = Path(__file__).resolve().parent.parent.parent
sys.path.append(str(backend_path))

from dotenv import load_dotenv  # noqa: E402

env_path = backend_path / ".env"
load_dotenv(dotenv_path=env_path)

from app.scripts._single_run import record_failure, record_rows, single_run  # noqa: E402
from app.services.ml_orders_ingestion.sweep_service import SweepResult, run_sweep  # noqa: E402

logger = logging.getLogger(__name__)

# Each pass has its own call and time limits and its own run lock, so this also caps the ML calls of one night:
# 2 x 3,000 (2,000 orders and shipments + 500 costs + 500 payments). One extra pass is enough to absorb the peaks
# seen in December 2026.
MAX_PASSES_PER_RUN = 2


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    for _ in range(MAX_PASSES_PER_RUN):
        result = run_sweep()
        _log_result(result)
        if result.error:  # with the flag off there is no error: nothing to do
            record_failure(f"barrido de órdenes de ML: {result.error}")
        record_rows(
            "barrido de órdenes de ML", result.orders_mapping_error + result.orders_write_error, result.orders_seen
        )
        if not result.ran or result.error or not result.budget_exhausted:
            break
    if result.budget_exhausted and not result.error:
        record_failure(f"barrido de órdenes de ML: no llegó al final, leído hasta {result.window_to}")
    if result.windows_pending:
        record_failure(f"barrido de órdenes de ML: {result.windows_pending} hora(s) sin leer completas")


def _log_result(result: SweepResult) -> None:
    if not result.ran:
        # `already running` is neither of those, and saying so sends whoever
        # reads this log looking at the wrong thing.
        reason = result.error or "flag off or misconfigured"
        logger.info("sync_ml_orders_ops: sweep did not run (%s)", reason)
        return
    if result.error:
        logger.error("sync_ml_orders_ops: sweep failed: %s", result.error)
        return
    # A pass that ran out of fetch budget covered only part of the window;
    # calling that "complete" is how a partial sweep passes for a finished one.
    if result.budget_exhausted:
        outcome = "sweep stopped early (fetch budget)"
    elif result.windows_pending:
        outcome = "sweep reached the end with hours not listed"
    else:
        outcome = "sweep complete"
    logger.info(
        "sync_ml_orders_ops: %s — seen=%s upserted=%s skipped_stale=%s "
        "mapping_error=%s out_of_window=%s unenumerable=%s pending=%s truncated=%s window=[%s, %s]",
        outcome,
        result.orders_seen,
        result.orders_upserted,
        result.orders_skipped_stale,
        result.orders_mapping_error,
        result.orders_out_of_window,
        result.windows_unenumerable,
        result.windows_pending,
        result.budget_exhausted,
        result.window_from,
        result.window_to,
    )


if __name__ == "__main__":
    with single_run(__file__):
        main()
