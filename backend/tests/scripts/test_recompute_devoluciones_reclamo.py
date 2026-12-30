"""The one-shot that recomputes what claims-in-total-gauss changes (S7)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.ml_order_metrics import MlOrderMetricsDirty
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentOps
from app.scripts.recompute_devoluciones_reclamo import parse_args, run
from tests.services.ml_ventas_desglose._bonificacion_capture import NET_OF_IVA, ORDER_ID, SHIPMENT_ID, seed_capture
from tests.services.ml_ventas_desglose.test_devuelta_por_reclamo import _facturar

DEVUELTA, CUBIERTA, CON_CARGO, VIVA, SIN_ENTREGAR = (ORDER_ID + n for n in range(5))


def _reembolsar(db, order_id: int, detalle: str) -> None:
    pago = db.query(MlPaymentOps).filter_by(order_id=order_id).one()
    pago.status, pago.transaction_amount_refunded = "refunded", pago.transaction_amount
    db.query(MlOrdersOps).filter_by(order_id=order_id).update(
        {
            "status": "cancelled",
            "covered_by_marketplace": None,
            "raw_order": {"payments": [{"id": pago.payment_id, "status_detail": detalle}]},
        }
    )


@pytest.fixture()
def ventas(db):
    seed_capture(db, order_id=DEVUELTA, pack_id=None)
    for order_id in (CUBIERTA, CON_CARGO, VIVA, SIN_ENTREGAR):
        seed_capture(db, order_id=order_id, seed_shared_rows=False, pack_id=None, shipping_id=None)
    db.query(MlShipmentOps).filter_by(shipment_id=SHIPMENT_ID).update({"status": "delivered"})
    _reembolsar(db, DEVUELTA, "bpp_refunded")
    _reembolsar(db, CUBIERTA, "bpp_covered")
    _reembolsar(db, SIN_ENTREGAR, "bpp_refunded")
    _facturar(db, "CDSD", "4990", CON_CARGO)
    return db


def _encoladas(db) -> list[int]:
    return sorted(row.order_id for row in db.query(MlOrderMetricsDirty).all())


def _marcadas(db) -> list[int]:
    return [oid for (oid,) in db.query(MlOrdersOps.order_id).filter(MlOrdersOps.covered_by_marketplace.is_(True))]


def test_counting_writes_nothing(ventas) -> None:
    result = run(ventas, apply=False)

    assert (result.devueltas, result.cubiertas, result.con_cargo) == ({DEVUELTA}, {CUBIERTA}, {CON_CARGO})
    assert result.sin_marcar == [CUBIERTA]
    assert (_encoladas(ventas), _marcadas(ventas)) == ([], [])


def test_apply_marks_and_enqueues_only_the_affected_and_twice_is_harmless(ventas) -> None:
    run(ventas, apply=True)
    otra_vez = run(ventas, apply=True)

    assert _marcadas(ventas) == [CUBIERTA]
    assert otra_vez.sin_marcar == []
    assert _encoladas(ventas) == [DEVUELTA, CUBIERTA, CON_CARGO]


def test_it_says_how_much_total_gauss_moves(db) -> None:
    seed_capture(db)
    db.query(MlShipmentOps).filter_by(shipment_id=SHIPMENT_ID).update({"status": "delivered"})
    _reembolsar(db, ORDER_ID, "bpp_refunded")
    db.commit()

    result = run(db, apply=False)

    # The bonus without IVA, less our logistics; the fees of the capture were not given back here.
    assert result.total_antes == Decimal("0")
    assert result.total_despues < NET_OF_IVA - Decimal("1000")
    assert result.sin_numero == 0


def test_counting_is_the_default() -> None:
    assert parse_args([]).apply is False
    assert parse_args(["--apply"]).apply is True
