"""One-shot: recompute the stored Total Gauss of every ML sale with a refund.

gauss-devoluciones changed how a refund enters the IVA split (a negative sale
at the refunded product's rate) and made a cancelled, fully refunded order a
Total Gauss of 0. No formula version bump: only refunded orders change, so this
enqueues exactly those into `ml_order_metrics_dirty` and the regular
`order_metrics.drain` worker recomputes them. Enqueued at the BULK tier
(`order_metrics_enqueue_system`, reason `divergence`): live work is claimed
first, and an order already in the queue is left as it is.

Typical ops (post-deploy, on the API/worker host):

    cd backend
    python -m app.scripts.recompute_gauss_devoluciones          # counts only
    python -m app.scripts.recompute_gauss_devoluciones --apply  # enqueues

Counting is the default and only reads: it prints how many orders would be
enqueued, by order status and by the reason their stored Total Gauss carries
today. Nothing is enqueued without `--apply`.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.ml_order_metrics import MlOrderMetrics
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentOps
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.order_metrics.queue import enqueue_order_metrics

logger = get_logger("scripts.recompute_gauss_devoluciones")

BATCH_SIZE = 500
REASON = "divergence"


@dataclass
class Plan:
    order_ids: List[int] = field(default_factory=list)
    by_status: Counter = field(default_factory=Counter)
    by_reason: Counter = field(default_factory=Counter)


def plan(db: Session) -> Plan:
    """Every order with a refund on a payment that counts (the same
    `RELEVANT_PAYMENT_STATUSES` the split uses), with its order status and the
    reason its stored Total Gauss carries today (`ok`/`provisional` when it is
    resolved, `sin fila` when it has no metrics row yet)."""
    refunded = (
        db.query(MlPaymentOps.order_id)
        .filter(
            MlPaymentOps.status.in_(RELEVANT_PAYMENT_STATUSES),
            MlPaymentOps.transaction_amount_refunded > 0,
        )
        .distinct()
        .subquery()
    )
    rows = (
        db.query(
            MlOrdersOps.order_id, MlOrdersOps.status, MlOrderMetrics.gauss_status, MlOrderMetrics.unresolved_reason
        )
        .join(refunded, refunded.c.order_id == MlOrdersOps.order_id)
        .outerjoin(MlOrderMetrics, MlOrderMetrics.order_id == MlOrdersOps.order_id)
        .order_by(MlOrdersOps.order_id)
        .all()
    )
    result = Plan()
    for order_id, status, gauss_status, reason in rows:
        result.order_ids.append(int(order_id))
        result.by_status[status or "sin estado"] += 1
        result.by_reason[reason or gauss_status or "sin fila"] += 1
    return result


def enqueue(db: Session, order_ids: Sequence[int]) -> None:
    """Bulk-tier enqueue on PostgreSQL (`ON CONFLICT DO NOTHING`, like the
    reconcile/divergence sweeps); the ORM upsert elsewhere (the SQLite test
    database has no PL/pgSQL)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT order_metrics_enqueue_system(CAST(:ids AS bigint[]), :reason)"),
            {"ids": list(order_ids), "reason": REASON},
        )
    else:
        enqueue_order_metrics(db, order_ids, REASON)


def run(db: Session, *, apply: bool) -> Plan:
    result = plan(db)
    print(f"Órdenes con devolución: {len(result.order_ids)}")
    print("Por estado de la orden:", dict(result.by_status.most_common()))
    print("Por motivo actual del Total Gauss:", dict(result.by_reason.most_common()))
    if not apply:
        print("Solo conteo: no se encoló nada (usá --apply para encolar).")
        db.rollback()
        return result
    for start in range(0, len(result.order_ids), BATCH_SIZE):
        enqueue(db, result.order_ids[start : start + BATCH_SIZE])
        db.commit()
    print(f"Encoladas {len(result.order_ids)} órdenes; el worker order_metrics.drain las recalcula.")
    logger.info("✅ recompute_gauss_devoluciones: %s órdenes encoladas", len(result.order_ids))
    return result


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Encola las órdenes. Sin esto, solo cuenta.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    db = SessionLocal()
    try:
        run(db, apply=args.apply)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
