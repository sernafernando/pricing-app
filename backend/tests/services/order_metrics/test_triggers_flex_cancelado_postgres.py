"""What recomputes a cancelled Flex sale (flex-cancelled-shipping-tick, S7), and that a live one is left alone. Real
Postgres only. Invented ids."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.services.order_metrics.test_triggers_config_postgres import (
    _clear_dirty,
    _dirty_row,
    _insert_etiqueta,
    _insert_order,
    _insert_shipment,
)

pytestmark = pytest.mark.postgres

CANCELADA, HERMANA, VIVA, COLECTA = 540001, 540002, 540003, 540004
FLEX, FLEX_VIVO, OTRO_MODO = 940001, 940002, 940003
TODAS = (CANCELADA, HERMANA, VIVA, COLECTA)
VISITA = {"status_history": {"date_first_visit": "2026-12-01T15:20:00.000-03:00"}}


@pytest.fixture()
def ventas(pg_order_metrics_config_triggers_db):
    """Two cancelled orders of one Flex shipment, a live Flex sale, and a cancelled one by Colecta."""
    s = pg_order_metrics_config_triggers_db
    for shipment, mode in ((FLEX, "self_service"), (FLEX_VIVO, "self_service"), (OTRO_MODO, "cross_docking")):
        _insert_shipment(s, shipment, mode)
        _insert_etiqueta(s, shipment)
    for order_id, shipment, status in (
        (CANCELADA, FLEX, "cancelled"),
        (HERMANA, FLEX, "cancelled"),
        (VIVA, FLEX_VIVO, "paid"),
        (COLECTA, OTRO_MODO, "cancelled"),
    ):
        _insert_order(s, order_id, shipping_id=shipment, status=status)
    s.commit()
    _clear_dirty(s)
    yield s
    s.rollback()
    envios = [FLEX, FLEX_VIVO, OTRO_MODO]
    s.execute(text("DELETE FROM etiquetas_envio WHERE shipping_id = ANY(:s)"), {"s": [str(e) for e in envios]})
    s.execute(text("DELETE FROM ml_orders_ops WHERE order_id = ANY(:o)"), {"o": list(TODAS)})
    s.execute(text("DELETE FROM ml_shipments_ops WHERE shipment_id = ANY(:s)"), {"s": envios})
    s.commit()
    _clear_dirty(s)


def _encoladas(s, sql: str, **params) -> set:
    _clear_dirty(s)
    s.execute(text(sql), params)
    s.commit()
    return {o for o in TODAS if _dirty_row(s, o) is not None}


ORDEN = "UPDATE ml_orders_ops SET {} WHERE order_id = :id"
ENVIO = "UPDATE ml_shipments_ops SET {} WHERE shipment_id = :id"


def test_a_cancellation_or_its_undo_recomputes_the_whole_shipment(ventas) -> None:
    assert _encoladas(ventas, ORDEN.format("status = 'paid'"), id=HERMANA) == {CANCELADA, HERMANA}
    assert _encoladas(ventas, ORDEN.format("status = 'cancelled'"), id=HERMANA) == {CANCELADA, HERMANA}
    assert _encoladas(ventas, ORDEN.format("covered_by_marketplace = true"), id=HERMANA) == {CANCELADA, HERMANA}


def test_changes_of_live_sales_and_other_modes_enqueue_nothing(ventas) -> None:
    assert _encoladas(ventas, ORDEN.format("status = 'partially_refunded'"), id=VIVA) == set()
    assert _encoladas(ventas, ORDEN.format("status = status"), id=CANCELADA) == set()
    assert _encoladas(ventas, ORDEN.format("status = 'paid'"), id=COLECTA) == set()
    assert _encoladas(ventas, ENVIO.format("status = 'delivered'"), id=FLEX_VIVO) == set()
    assert _encoladas(ventas, ENVIO.format("status = 'delivered'"), id=OTRO_MODO) == set()


def test_delivered_or_not_recomputes_the_cancelled_ones(ventas) -> None:
    assert _encoladas(ventas, ENVIO.format("status = 'delivered'"), id=FLEX) == {CANCELADA, HERMANA}
    assert _encoladas(ventas, ENVIO.format("status = 'not_delivered'"), id=FLEX) == {CANCELADA, HERMANA}
    assert _encoladas(ventas, ENVIO.format("status = 'cancelled'"), id=FLEX) == set()


def test_mls_visit_recomputes_and_the_rest_of_the_shipment_does_not(ventas) -> None:
    poner = ENVIO.format("raw_shipment = CAST(:raw AS jsonb)")
    assert _encoladas(ventas, poner, id=FLEX, raw=json.dumps({"status_history": {}})) == set()
    assert _encoladas(ventas, poner, id=FLEX, raw=json.dumps(VISITA)) == {CANCELADA, HERMANA}
    assert _encoladas(ventas, poner, id=FLEX, raw=json.dumps({**VISITA, "tracking": "otro"})) == set()
    assert _encoladas(ventas, poner, id=FLEX_VIVO, raw=json.dumps(VISITA)) == set()


def test_the_tick_recomputes_its_shipment(ventas) -> None:
    tilde = "UPDATE etiquetas_envio SET visita_cobrada = {} WHERE shipping_id = :id"
    assert _encoladas(ventas, tilde.format("true"), id=str(FLEX)) == {CANCELADA, HERMANA}
    assert _encoladas(ventas, tilde.format("true"), id=str(FLEX)) == set()
    assert _encoladas(ventas, tilde.format("NULL"), id=str(FLEX)) == {CANCELADA, HERMANA}
