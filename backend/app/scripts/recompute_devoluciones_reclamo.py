"""One-shot: recompute the stored numbers that claims-in-total-gauss changes.

Three groups of stored sales, and no other (no formula version bump):

- the ones ML covered (`bpp_covered`): the formulas read it from the payment, but Métricas needs the stored mark
  `covered_by_marketplace`, never written before, to count them as sales: it is marked here;
- the ones given back through a claim, stored with Total Gauss 0;
- the ones with ML's return charge, partial returns included.

`--apply` marks the first and enqueues all of them into `ml_order_metrics_dirty`, at the bulk tier; the regular
`order_metrics.drain` worker recomputes them, Métricas included.

Typical ops (post-deploy, on the API/worker host, with the owner's OK):

    cd backend
    python -m app.scripts.recompute_devoluciones_reclamo          # counts only
    python -m app.scripts.recompute_devoluciones_reclamo --apply  # marks and enqueues

Counting is the default and only reads: it also says how much Total Gauss moves. Running it twice is harmless.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterator, List, Optional, Sequence, Set

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.ml_billing import MlBillingCharge, MlBillingChargeOrder
from app.models.ml_order_metrics import MlOrderMetrics
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentOps
from app.scripts.recompute_gauss_devoluciones import BATCH_SIZE, enqueue
from app.services.ml_ventas_desglose.deducciones import SUBTIPOS_ENVIO_DEVOLUCION
from app.services.ml_ventas_desglose.flex_cancelado import CANCELADA
from app.services.ml_ventas_desglose.pagos_cubiertos import pagos_que_cubrio_ml
from app.services.order_metrics.compute import compute_order_metrics

logger = get_logger("scripts.recompute_devoluciones_reclamo")


@dataclass
class Plan:
    cubiertas: Set[int] = field(default_factory=set)
    # Of `cubiertas`, the ones not marked yet.
    sin_marcar: List[int] = field(default_factory=list)
    devueltas: Set[int] = field(default_factory=set)
    con_cargo: Set[int] = field(default_factory=set)
    # Of `devueltas` and `con_cargo`, without the ones ML covered: those need the mark first.
    sin_numero: int = 0
    total_antes: Decimal = Decimal("0")
    total_despues: Decimal = Decimal("0")

    @property
    def order_ids(self) -> List[int]:
        return sorted(self.cubiertas | self.devueltas | self.con_cargo)


def _tandas(ids: Sequence[int]) -> Iterator[Sequence[int]]:
    for start in range(0, len(ids), BATCH_SIZE):
        yield ids[start : start + BATCH_SIZE]


def plan(db: Session) -> Plan:
    result = Plan()
    reembolsadas = sorted(
        {oid for (oid,) in db.query(MlPaymentOps.order_id).filter(MlPaymentOps.transaction_amount_refunded > 0)}
    )
    canceladas: Set[int] = set()
    for tanda in _tandas(reembolsadas):
        for order_id, status, marcada, raw in db.query(
            MlOrdersOps.order_id, MlOrdersOps.status, MlOrdersOps.covered_by_marketplace, MlOrdersOps.raw_order
        ).filter(MlOrdersOps.order_id.in_(tanda)):
            if pagos_que_cubrio_ml((raw or {}).get("payments")):
                result.cubiertas.add(order_id)
                if marcada is not True:
                    result.sin_marcar.append(order_id)
            elif status == CANCELADA:
                canceladas.add(order_id)
    result.sin_marcar.sort()
    result.con_cargo = {
        oid
        for (oid,) in db.query(MlBillingChargeOrder.order_id)
        .join(MlBillingCharge, MlBillingCharge.detail_id == MlBillingChargeOrder.detail_id)
        .filter(MlBillingCharge.detail_sub_type.in_(SUBTIPOS_ENVIO_DEVOLUCION))
    }
    for tanda in _tandas(sorted(canceladas | (result.con_cargo - result.cubiertas))):
        guardado = dict(
            db.query(MlOrderMetrics.order_id, MlOrderMetrics.total_gauss)
            .filter(MlOrderMetrics.order_id.in_(tanda))
            .all()
        )
        # The formula itself says which ones were given back, never the conditions again.
        for order_id, metricas in compute_order_metrics(db, tanda).items():
            if metricas.devuelta:
                result.devueltas.add(order_id)
            elif order_id not in result.con_cargo:
                continue
            result.sin_numero += metricas.total_gauss is None
            result.total_antes += guardado.get(order_id) or Decimal("0")
            result.total_despues += metricas.total_gauss or Decimal("0")
    return result


def run(db: Session, *, apply: bool) -> Plan:
    result = plan(db)
    print(f"Ventas que cubrió ML: {len(result.cubiertas)} (sin marcar: {len(result.sin_marcar)})")
    print(f"Ventas devueltas por un reclamo: {len(result.devueltas)}")
    print(f"Ventas con cargo de ML por la devolución: {len(result.con_cargo)}")
    print(
        f"Total Gauss de las devueltas y las que tienen cargo, sin las que cubrió ML: "
        f"{result.total_antes} -> {result.total_despues} (sin número: {result.sin_numero})"
    )
    if not apply:
        print("Solo conteo: no se escribió nada (usá --apply para marcar y encolar).")
        db.rollback()
        return result
    for tanda in _tandas(result.sin_marcar):
        db.query(MlOrdersOps).filter(MlOrdersOps.order_id.in_(tanda)).update(
            {MlOrdersOps.covered_by_marketplace: True}, synchronize_session=False
        )
        db.commit()
    for tanda in _tandas(result.order_ids):
        enqueue(db, tanda)
        db.commit()
    print(f"Encoladas {len(result.order_ids)} ventas; el worker order_metrics.drain las recalcula.")
    logger.info("✅ recompute_devoluciones_reclamo: %s ventas encoladas", len(result.order_ids))
    return result


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Marca y encola las ventas. Sin esto, solo cuenta.")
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
