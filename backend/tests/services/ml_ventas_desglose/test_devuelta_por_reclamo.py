"""A sale delivered and given back through a claim shows what it cost us (claims-in-total-gauss S1-S3).

The sale is a REAL capture (`_bonificacion_capture`: $8,990 of ML's bonus, $1,000 of our logistics); the return on
top of it is set here."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_billing import MlBillingCharge, MlBillingChargeOrder
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.services.ml_ventas_desglose.flex_cancelado import SituacionVenta, situacion_de_venta
from app.services.order_metrics.compute import compute_order_metrics
from app.services.order_metrics.types import GaussStatus

from ._bonificacion_capture import NET_OF_IVA, ORDER_ID, SHIPMENT_ID, seed_capture

D = Decimal
DEVOLUCION = "envio_devolucion"


def _devolver(db, *, estado_envio: str = "delivered", cargo_no_devuelto: str = "0") -> None:
    """Cancelled and refunded in full. `cargo_no_devuelto`: what ML kept of its sale fee."""
    db.query(MlOrdersOps).filter_by(order_id=ORDER_ID).update({"status": "cancelled", "covered_by_marketplace": False})
    db.query(MlShipmentOps).filter_by(shipment_id=SHIPMENT_ID).update({"status": estado_envio})
    pago = db.query(MlPaymentOps).filter_by(order_id=ORDER_ID).one()
    pago.status, pago.transaction_amount_refunded = "refunded", pago.transaction_amount
    for cargo in db.query(MlPaymentCharge).filter_by(payment_id=pago.payment_id):
        cargo.refunded = cargo.amount - (D(cargo_no_devuelto) if cargo.name == "meli_percentage_fee" else 0)
    db.commit()


def _facturar(db, sub_tipo: str, importe: str | None, *order_ids: int, detail_id: str = "1") -> None:
    db.add(
        MlBillingCharge(detail_id=detail_id, detail_sub_type=sub_tipo, amount=None if importe is None else D(importe))
    )
    db.flush()
    for order_id in order_ids or (ORDER_ID,):
        db.add(MlBillingChargeOrder(detail_id=detail_id, order_id=order_id))
    db.commit()


def _metricas(db):
    return compute_order_metrics(db, [ORDER_ID])[ORDER_ID]


def _lineas(metricas) -> dict:
    return {code: monto for code, monto, _concepto in metricas.lineas}


@pytest.mark.parametrize(
    "caso, cambia, espera",
    [
        ("returned through a claim", {}, SituacionVenta.DEVUELTA),
        ("ML says it did not cover it", {"cubierta_por_ml": False}, SituacionVenta.DEVUELTA),
        ("ML covered it: it is a sale", {"cubierta_por_ml": True}, SituacionVenta.OTRA),
        ("returned in part", {"reembolsada_entera": False}, SituacionVenta.OTRA),
        ("refunded in full but not cancelled", {"estado_orden": "paid"}, SituacionVenta.OTRA),
        ("never delivered", {"estado_envio": "not_delivered"}, SituacionVenta.CANCELADA_SIN_ENTREGAR),
    ],
)
def test_what_a_sale_is(caso, cambia, espera) -> None:
    devuelta = {
        "estado_orden": "cancelled",
        "cubierta_por_ml": None,
        "reembolsada_entera": True,
        "estado_envio": "delivered",
    }
    assert situacion_de_venta(**{**devuelta, **cambia}) is espera, caso


class TestReturnedInFull:
    def test_it_loses_our_logistics(self, db) -> None:
        seed_capture(db)
        _devolver(db)

        metricas = _metricas(db)

        assert metricas.gauss_status == GaussStatus.OK
        assert _lineas(metricas)["envio_flex"] == D("1000")
        # The product came back: no cost. ML's bonus stays in the net, as in a sale returned in part.
        assert _lineas(metricas)["costo_mercaderia"] == D("0")
        assert metricas.neto_sin_iva == NET_OF_IVA
        assert metricas.total_gauss == NET_OF_IVA - D("1000")
        assert metricas.devuelta is True

    def test_what_ml_did_not_give_back_is_a_loss_too(self, db) -> None:
        seed_capture(db)
        _devolver(db)
        sin_cargo = _metricas(db).total_gauss
        _devolver(db, cargo_no_devuelto="121.00")

        assert _metricas(db).total_gauss == sin_cargo - D("100.00")

    def test_it_has_no_markup(self, db) -> None:
        """Nothing was sold: it neither adds a cost nor moves the average markup."""
        seed_capture(db)
        _devolver(db)

        metricas = _metricas(db)

        assert (metricas.costo_mercaderia, metricas.markup_pct, metricas.markup_tp) == (None, None, None)

    def test_its_total_tp_is_the_same_loss(self, db) -> None:
        """No unit was kept, so the TP cost takes nothing off either, and there is no TP markup."""
        seed_capture(db)
        db.query(MlOrderItemCosto).filter_by(order_id=ORDER_ID).update(
            {
                "costo_tp_origen": D("5000"),
                "costo_tp_moneda": "ARS",
                "costo_tp_unitario_ars": D("5000"),
                "costo_tp_fuente": "t",
                "costo_tp_at": datetime(2026, 10, 5, tzinfo=timezone.utc),
            }
        )
        _devolver(db)

        metricas = _metricas(db)

        assert (metricas.total_tp, metricas.markup_tp) == (metricas.total_gauss, None)

    def test_an_unknown_logistics_cost_is_provisional(self, db) -> None:
        seed_capture(db)
        _devolver(db)
        db.query(EtiquetaEnvio).filter_by(shipping_id=str(SHIPMENT_ID)).delete()
        db.commit()

        metricas = _metricas(db)

        assert metricas.gauss_status == GaussStatus.PROVISIONAL
        assert metricas.total_gauss == NET_OF_IVA

    def test_never_delivered_is_still_zero(self, db) -> None:
        seed_capture(db)
        _devolver(db, estado_envio="not_delivered")
        # The capture carries ML's visit to the buyer's home; a person says the messenger does not charge it.
        db.query(EtiquetaEnvio).filter_by(shipping_id=str(SHIPMENT_ID)).update({"visita_cobrada": False})
        _facturar(db, "CDSD", "4990")

        metricas = _metricas(db)

        assert metricas.total_gauss == D("0")
        assert metricas.lineas == []
        assert metricas.devuelta is False


class TestReturnCharge:
    def test_its_own_line_without_iva(self, db) -> None:
        seed_capture(db)
        _devolver(db)
        sin_cargo = _metricas(db).total_gauss
        _facturar(db, "CDSD", "4990")

        metricas = _metricas(db)

        assert _lineas(metricas)[DEVOLUCION] == D("4123.97")  # 4990 / 1.21
        assert metricas.total_gauss == sin_cargo - D("4123.97")

    def test_what_ml_gave_back_leaves_no_line(self, db) -> None:
        seed_capture(db)
        _devolver(db)
        sin_cargo = _metricas(db)
        _facturar(db, "CDSD", "4990")
        _facturar(db, "BDSD", "-4990", detail_id="2")

        metricas = _metricas(db)

        assert DEVOLUCION not in _lineas(metricas)
        assert metricas.total_gauss == sin_cargo.total_gauss

    def test_given_back_more_than_billed_is_not_a_gain(self, db) -> None:
        seed_capture(db)
        _devolver(db)
        sin_cargo = _metricas(db)
        _facturar(db, "BDSD", "-27840")

        metricas = _metricas(db)

        assert DEVOLUCION not in _lineas(metricas)
        assert metricas.total_gauss == sin_cargo.total_gauss

    def test_a_sale_that_was_not_cancelled_pays_it_too(self, db) -> None:
        """A partial return, or one ML covered: the charge is as real."""
        seed_capture(db)
        antes = _metricas(db)
        _facturar(db, "CDSD", "4990")

        assert _metricas(db).total_gauss == antes.total_gauss - D("4123.97")

    @pytest.mark.parametrize("sub_tipo, importe", [("CXD", "9590"), ("CDSD", None)])
    def test_no_other_charge_enters(self, db, sub_tipo, importe) -> None:
        seed_capture(db)
        antes = _metricas(db)
        _facturar(db, sub_tipo, importe)

        assert _metricas(db).total_gauss == antes.total_gauss

    def test_a_charge_shared_by_two_sales_counts_once(self, db) -> None:
        seed_capture(db)
        otra = ORDER_ID + 1
        seed_capture(db, order_id=otra, seed_shared_rows=False)
        _facturar(db, "CDSD", "4990.01", ORDER_ID, otra)

        metricas = compute_order_metrics(db, [ORDER_ID, otra])

        assert sum(_lineas(metricas[oid])[DEVOLUCION] for oid in (ORDER_ID, otra)) == D("4123.98")
