"""One-shot: recompute the stored numbers of the Flex sales cancelled before they were delivered.

flex-cancelled-shipping-tick changed what those sales count (no ML bonus, no buyer shipping, and our logistics only
when they went to the buyer's home). No formula version bump: only they change, so this enqueues exactly those into
`ml_order_metrics_dirty`, at the bulk tier, and the regular `order_metrics.drain` worker recomputes them.

Typical ops (post-deploy, on the API/worker host, with the owner's OK):

    cd backend
    python -m app.scripts.recompute_flex_cancelados          # counts only
    python -m app.scripts.recompute_flex_cancelados --apply  # enqueues

Counting is the default and only reads. Running it twice is harmless.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.ml_orders_ops import MlOrdersOps
from app.scripts.recompute_gauss_devoluciones import BATCH_SIZE, enqueue
from app.services.ml_ventas_desglose.flex_cancelado import CANCELADA, envios_flex_cancelados

logger = get_logger("scripts.recompute_flex_cancelados")


@dataclass
class Plan:
    order_ids: List[int] = field(default_factory=list)
    envios_cobrados: int = 0
    envios_sin_cobrar: int = 0


def plan(db: Session) -> Plan:
    """Every order of the rule (`envios_flex_cancelados`, never the conditions again), by batches of shipments."""
    por_envio: dict[int, List[int]] = {}
    for order_id, shipping_id in (
        db.query(MlOrdersOps.order_id, MlOrdersOps.shipping_id)
        .filter(MlOrdersOps.status == CANCELADA, MlOrdersOps.shipping_id.isnot(None))
        .order_by(MlOrdersOps.order_id)
    ):
        por_envio.setdefault(shipping_id, []).append(order_id)
    result = Plan()
    envios = sorted(por_envio)
    for start in range(0, len(envios), BATCH_SIZE):
        for shipping_id, envio in envios_flex_cancelados(db, envios[start : start + BATCH_SIZE]).items():
            result.order_ids += por_envio[shipping_id]
            result.envios_cobrados += envio.se_cobra
            result.envios_sin_cobrar += not envio.se_cobra
    result.order_ids.sort()
    return result


def run(db: Session, *, apply: bool) -> Plan:
    result = plan(db)
    print(f"Ventas Flex canceladas sin entregar: {len(result.order_ids)}")
    print(f"Envíos donde fueron hasta la casa: {result.envios_cobrados}; donde no: {result.envios_sin_cobrar}")
    if not apply:
        print("Solo conteo: no se encoló nada (usá --apply para encolar).")
        db.rollback()
        return result
    for start in range(0, len(result.order_ids), BATCH_SIZE):
        enqueue(db, result.order_ids[start : start + BATCH_SIZE])
        db.commit()
    print(f"Encoladas {len(result.order_ids)} ventas; el worker order_metrics.drain las recalcula.")
    logger.info("✅ recompute_flex_cancelados: %s ventas encoladas", len(result.order_ids))
    return result


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Encola las ventas. Sin esto, solo cuenta.")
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
