"""ML refunded the buyer with its own money (`bpp_covered`): we kept ours, so the sale is worth what it was before the
refund (claims-in-total-gauss S4). gbs checked it against Mercado Pago's report on 2026-12-30."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.services.ml_ventas_desglose.breakdown_service import (
    compute_breakdown,
    compute_neto_by_order_ids,
    compute_neto_desglose_by_order_ids,
)
from app.services.ml_ventas_desglose.devoluciones import unidades_devueltas_by_order
from app.services.ml_ventas_desglose.iva import descomponer_neto
from app.services.order_metrics.compute import compute_order_metrics
from tests.services.ml_ventas_desglose._bonificacion_capture import ORDER_ID, seed_capture


def _reembolsar(db, detalle: str) -> None:
    """Refunded in full, as ML leaves it: the payment's charges say they were given back, although a covered one ends
    up charged again."""
    [pago] = db.query(MlPaymentOps).filter_by(order_id=ORDER_ID).all()
    pago.status, pago.transaction_amount_refunded = "refunded", pago.transaction_amount
    for cargo in db.query(MlPaymentCharge).filter_by(payment_id=pago.payment_id):
        cargo.refunded = cargo.amount
    db.query(MlOrdersOps).filter_by(order_id=ORDER_ID).update(
        {
            "status": "cancelled",
            "covered_by_marketplace": detalle == "bpp_covered",
            "raw_order": {"payments": [{"id": pago.payment_id, "status": "refunded", "status_detail": detalle}]},
        }
    )
    db.commit()


def _todo(db) -> dict:
    """Every path to the money of the sale."""
    metricas = compute_order_metrics(db, [ORDER_ID])[ORDER_ID]
    iva = descomponer_neto(db, [ORDER_ID])[ORDER_ID]
    panel = compute_breakdown(db, [ORDER_ID])
    return {
        "neto": compute_neto_by_order_ids(db, [ORDER_ID])[ORDER_ID],
        "desglose": compute_neto_desglose_by_order_ids(db, [ORDER_ID])[ORDER_ID],
        "iva": (iva.neto_sin_iva, iva.reconcilia, iva.base_varios, iva.con_devolucion, iva.componentes),
        "panel": (panel.neto, panel.incompleto, panel.lines),
        "devueltas": unidades_devueltas_by_order(db, [ORDER_ID])[ORDER_ID],
        "metricas": (
            metricas.neto,
            metricas.costo_mercaderia,
            metricas.total_gauss,
            metricas.markup_pct,
            metricas.gauss_status,
            metricas.lineas,
        ),
    }


@pytest.mark.parametrize("estado_envio", ["delivered", "not_delivered"])
@pytest.mark.parametrize("marca", [True, None])
def test_a_covered_sale_is_worth_what_it_was_before_the_refund(db, marca, estado_envio) -> None:
    """`marca` None: stored before the ingestion wrote it. The payment is the proof, so it is never taken for a
    returned sale while the repair script has not run."""
    seed_capture(db)
    antes = _todo(db)
    _reembolsar(db, "bpp_covered")
    db.query(MlOrdersOps).filter_by(order_id=ORDER_ID).update({"covered_by_marketplace": marca})
    db.query(MlShipmentOps).update({"status": estado_envio})
    db.commit()
    assert _todo(db) == antes
    assert antes["metricas"][1] == Decimal("6000.00")


@pytest.mark.parametrize("detalle", ["bpp_refunded", "refunded"])
def test_any_other_refund_is_a_refund(db, detalle) -> None:
    seed_capture(db)
    antes = _todo(db)
    _reembolsar(db, detalle)
    despues = _todo(db)
    assert despues["neto"] < antes["neto"]
    assert despues["iva"][3] is True
    assert despues["devueltas"] != {}


def test_only_the_payment_ml_covered(db) -> None:
    """Two payments, one covered: the other one's refund still counts."""
    seed_capture(db)
    antes = compute_neto_by_order_ids(db, [ORDER_ID])[ORDER_ID]
    _reembolsar(db, "bpp_covered")
    db.add(
        MlPaymentOps(
            payment_id=1,
            order_id=ORDER_ID,
            status="refunded",
            transaction_amount=Decimal("500"),
            net_received_amount=Decimal("450"),
            transaction_amount_refunded=Decimal("500"),
        )
    )
    db.commit()
    assert compute_neto_by_order_ids(db, [ORDER_ID])[ORDER_ID] == antes - Decimal("50")
