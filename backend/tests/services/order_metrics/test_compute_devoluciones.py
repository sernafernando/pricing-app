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

from datetime import date, datetime, timezone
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

    def test_cost_counts_only_the_units_the_customer_kept(self, db) -> None:
        """Owner (2026-12-21): "las que se quedó el cliente". CPE220: 3 sold,
        1 refunded -> the cost of 2."""
        _varios(db)
        order_id = _seed_cpe220_partial_refund(db)

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.costo_mercaderia == Decimal("20.00")  # 2 kept x 10.00

    def test_varios_counts_only_the_units_the_customer_kept(self, db) -> None:
        db.add(VariosVentaPct(porcentaje=Decimal("1.00"), fecha_desde=date(2020, 1, 1), fecha_hasta=None))
        db.commit()
        order_id = _seed_cpe220_partial_refund(db)
        from app.models.ml_orders_ops import MlOrdersOps

        db.query(MlOrdersOps).filter_by(order_id=order_id).update(
            {"date_created": datetime(2026, 10, 17, tzinfo=timezone.utc)}
        )
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        # 2 kept units without IVA: 404865/1.105 - 134955/1.105 = 366393.67 - 122131.22
        varios = next(monto for code, monto, _c in metrics.lineas if code == "varios")
        assert abs(varios) == Decimal("2442.62")  # 1% of 244262.45

    def test_tp_cost_counts_only_the_units_the_customer_kept(self, db) -> None:
        from app.models.ml_order_item_costo import MlOrderItemCosto

        _varios(db)
        order_id = _seed_cpe220_partial_refund(db)
        db.query(MlOrderItemCosto).filter_by(order_id=order_id).update(
            {
                "costo_tp_unitario_ars": Decimal("8.00"),
                "costo_tp_origen": Decimal("8.00"),
                "costo_tp_moneda": "ARS",
                "costo_tp_fuente": "lista8_ingesta",
                "costo_tp_at": datetime(2026, 10, 17, tzinfo=timezone.utc),
            }
        )
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.costo_tp == Decimal("16.00")  # 2 kept x 8.00

    def test_a_money_only_refund_keeps_every_unit(self, db) -> None:
        """Production shape: 1 unit at 594999, 59499.90 (10%) given back --
        no unit came back, the customer kept it, so its cost stays."""
        _varios(db)
        order_id = 7201
        _order(db, order_id)
        _line(db, order_id, "MLA-1", Decimal("594999.00"), Decimal("21.00"), 1)
        _payment(
            db,
            72011,
            order_id,
            status="approved",
            transaction_amount=Decimal("594999.00"),
            shipping_amount=Decimal("0.00"),
            net_received_amount=Decimal("594999.00"),
            transaction_amount_refunded=Decimal("59499.90"),
        )
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.costo_mercaderia == Decimal("10.00")
        assert metrics.iva_reconcilia is True

    def test_a_money_only_refund_keeps_the_whole_varios_base(self, db) -> None:
        """Same production shape: no unit came back, so the "% de varios"
        base is the whole unit too, not the unit minus the money returned."""
        db.add(VariosVentaPct(porcentaje=Decimal("1.00"), fecha_desde=date(2020, 1, 1), fecha_hasta=None))
        order_id = 7203
        _order(db, order_id)
        from app.models.ml_orders_ops import MlOrdersOps

        db.query(MlOrdersOps).filter_by(order_id=order_id).update(
            {"date_created": datetime(2026, 10, 17, tzinfo=timezone.utc)}
        )
        _line(db, order_id, "MLA-1", Decimal("594999.00"), Decimal("21.00"), 1)
        _payment(
            db,
            72031,
            order_id,
            status="approved",
            transaction_amount=Decimal("594999.00"),
            shipping_amount=Decimal("0.00"),
            net_received_amount=Decimal("594999.00"),
            transaction_amount_refunded=Decimal("59499.90"),
        )
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        varios = next(monto for code, monto, _c in metrics.lineas if code == "varios")
        assert abs(varios) == Decimal("4917.35")  # 1% of 594999 / 1.21 = 491734.71

    def test_an_ambiguous_refunded_line_leaves_the_cost_unknown(self, db) -> None:
        """Two lines at the same rate and price explain the refunded unit: the
        rate is known (the split closes) but whose cost came back is not."""
        _varios(db)
        order_id = 7202
        _order(db, order_id)
        _line(db, order_id, "MLA-A", Decimal("500.00"), Decimal("10.50"), 1)
        _line(db, order_id, "MLA-B", Decimal("500.00"), Decimal("10.50"), 1)
        _payment(
            db,
            72021,
            order_id,
            status="approved",
            transaction_amount=Decimal("1000.00"),
            net_received_amount=Decimal("1000.00"),
            transaction_amount_refunded=Decimal("500.00"),
        )
        db.commit()

        metrics = compute_order_metrics(db, [order_id])[order_id]

        assert metrics.iva_reconcilia is True
        assert metrics.costo_mercaderia is None
        assert metrics.unresolved_reason == "costo_mercaderia"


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

        # Not zeroed by fix b: the normal chain runs (every unit came back,
        # so the cost of the kept units is 0).
        assert metrics.lineas != []
        assert metrics.costo_mercaderia == Decimal("0.00")
