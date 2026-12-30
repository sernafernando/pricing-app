"""A Flex sale cancelled before it was delivered (flex-cancelled-shipping-tick).

The rule has ONE definition, `situacion_de_venta`, with one test per case; the rest checks that every number of the
sale reads it. The sale is a REAL capture (`_bonificacion_capture`: $8,990 of ML's bonus, $1,000 of our logistics);
the cancellation on top of it is set here."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.services.ml_ventas_desglose.breakdown_service import (
    CONCEPTO_BONIFICACION_ENVIO,
    CONCEPTO_ENVIO_COMPRADOR,
    REASON_FLEX_COST_UNKNOWN,
    compute_breakdown,
    compute_neto_by_order_ids,
    compute_neto_desglose_by_order_ids,
)
from app.services.ml_ventas_desglose.flex_cancelado import (
    SituacionVenta,
    cancelados_de_etiquetas,
    envios_cancelados_sin_entregar,
    envios_flex_cancelados,
    fecha_visita_ml,
    situacion_de_venta,
)
from app.services.order_metrics.compute import compute_order_metrics
from app.services.order_metrics.types import GaussStatus

from ._bonificacion_capture import ORDER_ID, SHIPMENT_ID, seed_capture
from ._envio_comprador_capture import SELF_SERVICE_PACK, seed_case

D = Decimal
VISITA = "2026-10-06T15:20:00.000-03:00"
HERMANA = ORDER_ID + 1

SIN_ENTREGAR = {
    "estado_orden": "cancelled",
    "cubierta_por_ml": None,
    "reembolsada_entera": True,
    "estado_envio": "cancelled",
}


@pytest.mark.parametrize(
    "caso, cambia, espera",
    [
        ("cancelled on the way", {}, SituacionVenta.CANCELADA_SIN_ENTREGAR),
        ("cancelled, ML says not delivered", {"estado_envio": "not_delivered"}, SituacionVenta.CANCELADA_SIN_ENTREGAR),
        ("cancelled, shipment state unknown", {"estado_envio": None}, SituacionVenta.CANCELADA_SIN_ENTREGAR),
        ("ML says it did not cover it", {"cubierta_por_ml": False}, SituacionVenta.CANCELADA_SIN_ENTREGAR),
        ("delivered: that is a claim", {"estado_envio": "delivered"}, SituacionVenta.OTRA),
        ("ML covered it: it is a sale", {"cubierta_por_ml": True}, SituacionVenta.OTRA),
        ("partial refund", {"reembolsada_entera": False}, SituacionVenta.OTRA),
        ("live sale", {"estado_orden": "paid", "reembolsada_entera": False}, SituacionVenta.OTRA),
        ("refunded but not cancelled", {"estado_orden": "partially_refunded"}, SituacionVenta.OTRA),
    ],
)
def test_what_a_sale_is(caso, cambia, espera) -> None:
    assert situacion_de_venta(**{**SIN_ENTREGAR, **cambia}) is espera, caso


@pytest.mark.parametrize(
    "raw, espera",
    [
        ({"status_history": {"date_first_visit": VISITA}}, VISITA),
        ({"status_history": {"date_first_visit": None}}, None),
        ({"status_history": {}}, None),
        ({"status_history": None}, None),
        ({}, None),
        (None, None),
        ("no es un objeto", None),
    ],
)
def test_the_visit_ml_recorded(raw, espera) -> None:
    assert fecha_visita_ml(raw) == espera


def _cancelar(db, *order_ids: int, shipment_id: int = SHIPMENT_ID, visita: str | None = None, estado="cancelled"):
    db.query(MlOrdersOps).filter(MlOrdersOps.order_id.in_(order_ids)).update(
        {"status": "cancelled", "covered_by_marketplace": None}
    )
    pagos = db.query(MlPaymentOps).filter(MlPaymentOps.order_id.in_(order_ids)).all()
    for pago in pagos:
        pago.status = "refunded"
        pago.transaction_amount_refunded = pago.transaction_amount
    for cargo in db.query(MlPaymentCharge).filter(MlPaymentCharge.payment_id.in_([p.payment_id for p in pagos])):
        cargo.refunded = cargo.amount
    envio = db.get(MlShipmentOps, shipment_id)
    envio.status = estado
    envio.raw_shipment = {**(envio.raw_shipment or {}), "status_history": {"date_first_visit": visita}}
    db.commit()


def _tildar(db, valor: bool | None) -> None:
    db.query(EtiquetaEnvio).filter_by(shipping_id=str(SHIPMENT_ID)).update({"visita_cobrada": valor})
    db.commit()


def _hermana(db) -> None:
    seed_capture(db, order_id=HERMANA, seed_shared_rows=False)


def _netos(db, order_id: int = ORDER_ID) -> tuple:
    """The neto by its three paths, plus the tooltip's deposited money."""
    return (
        compute_neto_by_order_ids(db, [order_id])[order_id],
        compute_breakdown(db, [order_id]).neto,
        compute_order_metrics(db, [order_id])[order_id].neto,
        compute_neto_desglose_by_order_ids(db, [order_id])[order_id][0],
    )


class TestWhoIsInTheRule:
    def test_visit_and_decision(self, db) -> None:
        seed_capture(db)
        _cancelar(db, ORDER_ID, visita=VISITA)

        envio = envios_flex_cancelados(db, [SHIPMENT_ID, None])[SHIPMENT_ID]
        assert (envio.visita_ml, envio.decision, envio.se_cobra) == (VISITA, None, True)
        assert cancelados_de_etiquetas(db) == {str(SHIPMENT_ID): envio}

        _tildar(db, False)
        assert envios_flex_cancelados(db, [SHIPMENT_ID])[SHIPMENT_ID].se_cobra is False

    def test_no_visit_is_not_charged_until_a_person_says_so(self, db) -> None:
        seed_capture(db)
        _cancelar(db, ORDER_ID)
        assert envios_flex_cancelados(db, [SHIPMENT_ID])[SHIPMENT_ID].se_cobra is False
        _tildar(db, True)
        assert envios_flex_cancelados(db, [SHIPMENT_ID])[SHIPMENT_ID].se_cobra is True

    def test_a_live_order_in_the_shipment_keeps_it_out(self, db) -> None:
        seed_capture(db)
        _hermana(db)
        _cancelar(db, ORDER_ID)
        assert envios_flex_cancelados(db, [SHIPMENT_ID]) == {}
        _cancelar(db, HERMANA)
        assert set(envios_flex_cancelados(db, [SHIPMENT_ID])) == {SHIPMENT_ID}

    def test_delivered_live_and_other_modes_stay_out(self, db) -> None:
        seed_capture(db)
        assert envios_flex_cancelados(db, [SHIPMENT_ID]) == {}
        _cancelar(db, ORDER_ID, estado="delivered")
        assert envios_flex_cancelados(db, [SHIPMENT_ID]) == {}
        _cancelar(db, ORDER_ID)
        db.get(MlShipmentOps, SHIPMENT_ID).logistic_type = "cross_docking"
        db.commit()
        assert envios_flex_cancelados(db, [SHIPMENT_ID]) == {}


class TestTheMoneyOfTheSale:
    @pytest.mark.parametrize("tilde", [None, True, False])
    def test_the_neto_has_no_bonus_by_any_path(self, db, tilde) -> None:
        seed_capture(db)
        _cancelar(db, ORDER_ID)
        _tildar(db, tilde)

        netos = _netos(db)

        assert len(set(netos)) == 1
        assert abs(netos[0]) < D("100")  # what is left of a payment given back, never the 8,990 bonus
        conceptos = [linea.concepto for linea in compute_breakdown(db, [ORDER_ID]).lines]
        assert CONCEPTO_BONIFICACION_ENVIO not in conceptos

    def test_the_neto_has_no_buyer_shipping(self, db) -> None:
        seed_case(db, SELF_SERVICE_PACK)
        envio_id = db.get(MlOrdersOps, SELF_SERVICE_PACK).shipping_id
        assert CONCEPTO_ENVIO_COMPRADOR in [ln.concepto for ln in compute_breakdown(db, [SELF_SERVICE_PACK]).lines]

        _cancelar(db, SELF_SERVICE_PACK, shipment_id=envio_id)

        conceptos = [ln.concepto for ln in compute_breakdown(db, [SELF_SERVICE_PACK]).lines]
        assert CONCEPTO_ENVIO_COMPRADOR not in conceptos and CONCEPTO_BONIFICACION_ENVIO not in conceptos
        assert len(set(_netos(db, SELF_SERVICE_PACK))) == 1

    def test_not_ticked_costs_nothing(self, db) -> None:
        seed_capture(db)
        _cancelar(db, ORDER_ID)

        metricas = compute_order_metrics(db, [ORDER_ID])[ORDER_ID]
        assert (metricas.total_gauss, metricas.lineas, metricas.gauss_status) == (D("0"), [], GaussStatus.OK)
        panel = compute_breakdown(db, [ORDER_ID])
        assert not [linea for linea in panel.lines if linea.origen == "propio"]
        assert REASON_FLEX_COST_UNKNOWN not in panel.incomplete_reasons

    def test_ticked_is_minus_our_logistics(self, db) -> None:
        seed_capture(db)
        _cancelar(db, ORDER_ID, visita=VISITA)

        metricas = compute_order_metrics(db, [ORDER_ID])[ORDER_ID]
        assert metricas.total_gauss == D("-1000.00")
        assert [(code, monto) for code, monto, _ in metricas.lineas] == [("envio_flex", D("1000.00"))]
        assert "Super Express" in metricas.lineas[0][2]
        assert (metricas.costo_mercaderia, metricas.markup_pct, metricas.total_tp) == (None, None, None)
        assert metricas.gauss_status == GaussStatus.OK
        (propio,) = [linea for linea in compute_breakdown(db, [ORDER_ID]).lines if linea.origen == "propio"]
        assert propio.monto == D("1000.00")

    def test_ticked_without_a_known_cost_says_what_is_missing(self, db) -> None:
        seed_capture(db)
        _cancelar(db, ORDER_ID, visita=VISITA)
        db.query(EtiquetaEnvio).update({"costo_override": None, "logistica_id": None})
        db.commit()

        metricas = compute_order_metrics(db, [ORDER_ID])[ORDER_ID]
        assert (metricas.total_gauss, metricas.gauss_status) == (D("0"), GaussStatus.PROVISIONAL)
        assert metricas.provisional_falta == "Envío Flex (costo propio)"
        assert REASON_FLEX_COST_UNKNOWN in compute_breakdown(db, [ORDER_ID]).incomplete_reasons

    def test_two_orders_of_the_shipment_split_one_cost(self, db) -> None:
        seed_capture(db)
        _hermana(db)
        _cancelar(db, ORDER_ID, HERMANA, visita=VISITA)

        metricas = compute_order_metrics(db, [ORDER_ID, HERMANA])
        assert [metricas[o].total_gauss for o in (ORDER_ID, HERMANA)] == [D("-500.00"), D("-500.00")]


class TestTheRestStaysAsToday:
    """Same numbers whatever the tick says: it is read only inside the rule."""

    @pytest.mark.parametrize("caso", ["delivered", "covered", "live", "live sibling"])
    def test_the_tick_changes_nothing(self, db, caso) -> None:
        seed_capture(db)
        if caso == "live sibling":
            _hermana(db)
        if caso != "live":
            _cancelar(db, ORDER_ID, visita=VISITA, estado="delivered" if caso == "delivered" else "cancelled")
        if caso == "covered":
            db.get(MlOrdersOps, ORDER_ID).covered_by_marketplace = True
            db.commit()

        def numeros():
            m = compute_order_metrics(db, [ORDER_ID])[ORDER_ID]
            return m.neto, m.neto_sin_iva, m.total_gauss, m.lineas, m.gauss_status

        antes = numeros()
        for valor in (True, False):
            _tildar(db, valor)
            assert numeros() == antes
        assert antes[0] > D("4000")  # it still carries its (share of the) bonus
        if caso in ("delivered", "live sibling"):
            assert antes[2] == D("0")


def test_the_parcel_is_out_whatever_happened_with_the_money(db) -> None:
    """Covered by ML it counts as a sale, but the parcel has to come back the same. Delivered, or with a live order in
    the shipment, it does not."""
    seed_capture(db)
    _cancelar(db, ORDER_ID)
    db.query(MlOrdersOps).filter_by(order_id=ORDER_ID).update({"covered_by_marketplace": True})
    db.commit()
    assert envios_flex_cancelados(db, [SHIPMENT_ID]) == {}
    [fila] = envios_cancelados_sin_entregar(db, [SHIPMENT_ID, None]).values()
    assert (fila.envio.shipment_id, [o.order_id for o in fila.ordenes]) == (SHIPMENT_ID, [ORDER_ID])

    _hermana(db)
    assert envios_cancelados_sin_entregar(db, [SHIPMENT_ID]) == {}

    _cancelar(db, ORDER_ID, HERMANA, estado="delivered")
    assert envios_cancelados_sin_entregar(db, [SHIPMENT_ID]) == {}
