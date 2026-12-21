"""RED/GREEN -- the Total Gauss of a sale with a refund (gauss-devoluciones,
fixes b and c).

b) A cancelled order refunded in full is not a sale: Total Gauss 0, `ok`, and
   no cost/markup, so it adds nothing to the sums and nothing to the weighted
   markup -- the same outcome the Métricas board already gives a cancelled
   order (`ml_daily_metrics/sales.py`, "not a sale"). Never `unresolved`.
c) A refund never reads as "IVA no concilia": the stored reason names the
   refund, and whether the refunded product could be identified.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.varios_venta_pct import VariosVentaPct
from app.services.order_metrics.compute import compute_order_metrics
from app.services.order_metrics.types import GaussStatus

from tests.services.ml_ventas_desglose.test_iva_devoluciones import (
    _line,
    _multi_rate_order,
    _order,
    _payment,
    _seed_cpe220_partial_refund,
    _seed_l530e_cancelled_full_refund,
)


def _varios(db) -> None:
    db.add(VariosVentaPct(porcentaje=Decimal("0.00"), fecha_desde=date(2020, 1, 1), fecha_hasta=None))
    db.commit()


class TestCancelledFullRefundIsZero:
    def test_total_gauss_is_zero_and_ok(self, db) -> None:
        _varios(db)
        order_id = _seed_l530e_cancelled_full_refund(db)

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.gauss_status == GaussStatus.OK
        assert metrics.total_gauss == Decimal("0")
        assert metrics.unresolved_reason is None
        assert metrics.provisional_falta is None
        assert metrics.lineas == []

    def test_it_carries_no_cost_and_no_markup(self, db) -> None:
        """A cost with a zero Total Gauss would drag the weighted markup down
        for goods that came back."""
        _varios(db)
        order_id = _seed_l530e_cancelled_full_refund(db)

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.costo_mercaderia is None
        assert metrics.markup_pct is None
        assert metrics.total_tp is None
        assert metrics.markup_tp is None


class TestPartialRefundResolves:
    def test_the_cpe220_order_gets_a_total_gauss(self, db) -> None:
        _varios(db)
        order_id = _seed_cpe220_partial_refund(db)

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.iva_reconcilia is True
        assert metrics.neto_sin_iva is not None
        assert metrics.total_gauss is not None
        assert metrics.gauss_status != GaussStatus.UNRESOLVED
        assert metrics.unresolved_reason is None
        # Partial refund: the cost chain is untouched by this change.
        assert metrics.costo_mercaderia == Decimal("30.00")  # 3 units x 10.00


class TestRefundReasonsNeverSayIvaNoConcilia:
    def test_unidentified_refunded_product(self, db) -> None:
        _varios(db)
        order_id = _multi_rate_order(db, 7101, "700.00")

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.gauss_status == GaussStatus.UNRESOLVED
        assert metrics.unresolved_reason == "devolucion_producto_no_identificado"

    def test_identified_refund_that_still_does_not_close(self, db) -> None:
        # Refund identified (one line), but the net carries 50 nobody explains.
        _varios(db)
        order_id = 7102
        _order(db, order_id)
        _line(db, order_id, "MLA-1", Decimal("1000.00"), Decimal("21.00"), 1)
        _payment(
            db,
            71021,
            order_id,
            status="approved",
            transaction_amount=Decimal("1000.00"),
            net_received_amount=Decimal("1050.00"),
            transaction_amount_refunded=Decimal("400.00"),
        )
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.gauss_status == GaussStatus.UNRESOLVED
        assert metrics.unresolved_reason == "venta_con_devolucion"

    def test_a_sale_without_refund_still_says_iva_no_reconcilia(self, db) -> None:
        _varios(db)
        order_id = 7103
        _order(db, order_id, status="paid")
        _line(db, order_id, "MLA-1", Decimal("1000.00"), Decimal("21.00"), 1)
        _payment(db, 71031, order_id, status="approved", net_received_amount=Decimal("1000.01"))
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.unresolved_reason == "iva_no_reconcilia"


class TestCoveredCancellationIsASale:
    def test_a_cancel_ml_covered_keeps_its_normal_total_gauss(self, db) -> None:
        """Review of #2801: Métricas counts a cancellation Mercado Libre
        covered as a sale (`ml_daily_metrics/sales.py`), so it is not zeroed."""
        from app.models.ml_orders_ops import MlOrdersOps

        _varios(db)
        order_id = _seed_l530e_cancelled_full_refund(db)
        db.query(MlOrdersOps).filter_by(order_id=order_id).update({"covered_by_marketplace": True})
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.costo_mercaderia == Decimal("10.00")
        assert metrics.lineas != []
        assert metrics.total_gauss != Decimal("0")
