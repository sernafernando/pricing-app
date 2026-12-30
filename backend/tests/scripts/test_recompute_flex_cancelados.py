"""The one-shot that recomputes the cancelled Flex sales (flex-cancelled-shipping-tick S8)."""

from __future__ import annotations

import pytest

from app.models.ml_order_metrics import MlOrderMetricsDirty
from app.scripts.recompute_flex_cancelados import parse_args, run
from tests.services.ml_ventas_desglose._bonificacion_capture import ORDER_ID, seed_capture
from tests.services.ml_ventas_desglose._envio_comprador_capture import CROSS_DOCKING, SELF_SERVICE_4990, seed_case
from tests.services.ml_ventas_desglose.test_flex_cancelado import VISITA, _cancelar


@pytest.fixture()
def ventas(db):
    """One in the rule, a live Flex sale, and a cancelled one by Colecta."""
    seed_capture(db)
    _cancelar(db, ORDER_ID, visita=VISITA)
    seed_case(db, SELF_SERVICE_4990)
    colecta = seed_case(db, CROSS_DOCKING)
    _cancelar(db, CROSS_DOCKING, shipment_id=colecta["orders"][0]["shipping_id"])
    return db


def _encoladas(db) -> list[int]:
    return [row.order_id for row in db.query(MlOrderMetricsDirty).all()]


def test_counting_enqueues_nothing(ventas) -> None:
    result = run(ventas, apply=False)
    assert (result.order_ids, result.envios_cobrados, result.envios_sin_cobrar) == ([ORDER_ID], 1, 0)
    assert _encoladas(ventas) == []


def test_apply_enqueues_only_the_affected_and_twice_is_harmless(ventas) -> None:
    run(ventas, apply=True)
    run(ventas, apply=True)
    assert _encoladas(ventas) == [ORDER_ID]


def test_counting_is_the_default() -> None:
    assert parse_args([]).apply is False
    assert parse_args(["--apply"]).apply is True
