"""RED/GREEN -- the one-shot that recomputes refunded sales (gauss-devoluciones)."""

from __future__ import annotations

from decimal import Decimal

from app.models.ml_order_metrics import MlOrderMetricsDirty
from app.models.ml_payments import MlPaymentOps
from app.scripts.recompute_gauss_devoluciones import parse_args, run

from tests.services.ml_ventas_desglose.test_iva_devoluciones import (
    _seed_cpe220_partial_refund,
    _seed_l530e_cancelled_full_refund,
)


def _seed(db) -> tuple[int, int]:
    partial = _seed_cpe220_partial_refund(db)
    full = _seed_l530e_cancelled_full_refund(db)
    # A rejected payment with a refund amount does not count, like in the split.
    db.add(
        MlPaymentOps(payment_id=1, order_id=partial, status="rejected", transaction_amount_refunded=Decimal("10.00"))
    )
    db.commit()
    return partial, full


def test_dry_run_counts_and_enqueues_nothing(db) -> None:
    partial, full = _seed(db)

    result = run(db, apply=False)

    assert result.order_ids == sorted([partial, full])
    assert dict(result.by_status) == {"partially_refunded": 1, "cancelled": 1}
    assert dict(result.by_reason) == {"sin fila": 2}
    assert db.query(MlOrderMetricsDirty).count() == 0


def test_run_enqueues_only_the_refunded_orders(db) -> None:
    partial, full = _seed(db)

    run(db, apply=True)

    assert sorted(row.order_id for row in db.query(MlOrderMetricsDirty).all()) == sorted([partial, full])


def test_counting_is_the_default_and_enqueueing_needs_apply() -> None:
    """Review of #2801: a bare run must only count; `--apply` enqueues."""
    assert parse_args([]).apply is False
    assert parse_args(["--apply"]).apply is True
