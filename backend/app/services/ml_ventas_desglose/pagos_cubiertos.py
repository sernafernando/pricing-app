"""Payments ML refunded with its own money: we kept ours, so for the sale nothing was given back.

The proof is the payment's `status_detail` `bpp_covered`, which gbs checked against Mercado Pago's report on
2026-12-30 (`mapper.py::map_order` stores it as `covered_by_marketplace`). The refund columns cannot tell: ML writes
the whole amount as refunded in both cases, and the charges stay marked as given back even after it charges them again.

`leer_pagos` is how the formulas read payments, so every formula on top (net, IVA split, units that came back, the
sale's panel) treats a covered one as any payment that was never refunded, with no rule of its own.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Collection, Container, Dict, List, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps

CUBIERTO_POR_ML = "bpp_covered"


class _SinReembolso:
    """The row as it is, with its refund at zero. Never the row itself: writing on it would reach the database."""

    __slots__ = ("_fila", "_en_cero")

    def __init__(self, fila: Any, en_cero: str) -> None:
        self._fila = fila
        self._en_cero = en_cero

    def __getattr__(self, name: str) -> Any:
        return Decimal("0") if name == self._en_cero else getattr(self._fila, name)


def pagos_que_cubrio_ml(pagos: Any) -> List[Any]:
    """The payments of an order, as ML sends them, that ML refunded with its own money. THE rule: the ingestion, the
    formulas and the script that marks the stored orders read it here."""
    if not isinstance(pagos, list):
        return []
    return [p for p in pagos if isinstance(p, dict) and p.get("status_detail") == CUBIERTO_POR_ML]


def pagos_cubiertos_por_orden(db: Session, order_ids: Collection[int]) -> Dict[int, Set[str]]:
    """The covered payments' ids of each order that has any. From the stored payments themselves, not from
    `covered_by_marketplace`: an order stored before the ingestion wrote that mark would pass for a returned sale."""
    if not order_ids:
        return {}
    filas = db.query(MlOrdersOps.order_id, MlOrdersOps.raw_order).filter(MlOrdersOps.order_id.in_(sorted(order_ids)))
    ids = {
        order_id: {str(pago.get("id")) for pago in pagos_que_cubrio_ml((raw or {}).get("payments"))}
        for order_id, raw in filas
    }
    return {order_id: pagos for order_id, pagos in ids.items() if pagos}


def _ids_cubiertos(db: Session, order_ids: Set[int]) -> Set[str]:
    return {pago for pagos in pagos_cubiertos_por_orden(db, order_ids).values() for pago in pagos}


def como_quedaron(
    db: Session, payments: Sequence[MlPaymentOps], charges: Sequence[MlPaymentCharge] = ()
) -> Tuple[List[MlPaymentOps], List[MlPaymentCharge]]:
    """`payments` and their `charges`, with no refund on the ones ML covered. No query when nothing was refunded."""
    reembolsados = {p.order_id for p in payments if p.transaction_amount_refunded}
    cubiertos = _ids_cubiertos(db, reembolsados) if reembolsados else set()
    if not cubiertos:
        return list(payments), list(charges)
    return (
        [_SinReembolso(p, "transaction_amount_refunded") if str(p.payment_id) in cubiertos else p for p in payments],
        [_SinReembolso(c, "refunded") if str(c.payment_id) in cubiertos else c for c in charges],
    )


def leer_pagos(
    db: Session, order_ids: Sequence[int], relevantes: Container[str]
) -> Tuple[List[MlPaymentOps], List[MlPaymentCharge]]:
    """Every payment of the orders and the charges of the ones in a `relevantes` status, `como_quedaron`. Bulk."""
    payments = db.query(MlPaymentOps).filter(MlPaymentOps.order_id.in_(order_ids)).all()
    payment_ids = [p.payment_id for p in payments if p.status in relevantes]
    charges: List[MlPaymentCharge] = []
    if payment_ids:
        charges = db.query(MlPaymentCharge).filter(MlPaymentCharge.payment_id.in_(payment_ids)).all()
    return como_quedaron(db, payments, charges)
