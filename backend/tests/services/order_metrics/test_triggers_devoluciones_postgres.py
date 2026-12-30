"""What recomputes a sale given back through a claim (claims-in-total-gauss S3, S4). Real Postgres."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.models.ml_billing import MlBillingCharge
from app.services.ml_billing_ingestion.ingestion_service import upsert_billing_charge
from app.services.ml_billing_ingestion.mapper import BillingChargeDTO

from .test_triggers_config_postgres import _clear_dirty, _dirty_row, _insert_order, _insert_shipment

pytestmark = pytest.mark.postgres

CANCELADA, VIVA, OTRA = 550001, 550002, 550003
COLECTA, COLECTA_VIVA = 950001, 950002
TODAS = (CANCELADA, VIVA, OTRA)


@pytest.fixture()
def ventas(pg_order_metrics_config_triggers_db):
    """By Colecta: one cancelled and one live sale. And one without a shipment."""
    s = pg_order_metrics_config_triggers_db
    _insert_shipment(s, COLECTA, "cross_docking")
    _insert_shipment(s, COLECTA_VIVA, "cross_docking")
    _insert_order(s, CANCELADA, shipping_id=COLECTA, status="cancelled")
    _insert_order(s, VIVA, shipping_id=COLECTA_VIVA, status="paid")
    _insert_order(s, OTRA, status="paid")
    s.commit()
    _clear_dirty(s)
    yield s
    s.rollback()
    s.execute(text("DELETE FROM ml_billing_charge_orders WHERE order_id = ANY(:o)"), {"o": list(TODAS)})
    s.execute(text("DELETE FROM ml_billing_charges WHERE detail_id LIKE 'claims-%'"))
    s.execute(text("DELETE FROM ml_orders_ops WHERE order_id = ANY(:o)"), {"o": list(TODAS)})
    s.execute(text("DELETE FROM ml_shipments_ops WHERE shipment_id = ANY(:s)"), {"s": [COLECTA, COLECTA_VIVA]})
    s.commit()
    _clear_dirty(s)


def _encoladas(s) -> set:
    s.commit()
    dirty = {o for o in TODAS if _dirty_row(s, o) is not None}
    _clear_dirty(s)
    return dirty


def _ordenar(s, order_id: int, cambio: str) -> set:
    s.execute(text(f"UPDATE ml_orders_ops SET {cambio} WHERE order_id = :id"), {"id": order_id})
    return _encoladas(s)


def _facturar(s, sub_tipo: str, importe: float, *order_ids: int) -> set:
    campos = {f: None for f in BillingChargeDTO.__dataclass_fields__}
    campos |= {"detail_id": "claims-1", "detail_sub_type": sub_tipo, "amount": importe, "order_ids": list(order_ids)}
    campos |= {"billing_source": "general", "raw_detail": {}}
    upsert_billing_charge(s, BillingChargeDTO(**campos))
    return _encoladas(s)


def test_ml_covering_a_sale_or_taking_it_back_recomputes_it(ventas) -> None:
    for order_id in (CANCELADA, VIVA):
        assert _ordenar(ventas, order_id, "covered_by_marketplace = true") == {order_id}
        assert _ordenar(ventas, order_id, "covered_by_marketplace = true") == set()
        assert _ordenar(ventas, order_id, "covered_by_marketplace = false") == {order_id}


def test_the_first_ingestion_with_the_flag_recomputes_nothing(ventas) -> None:
    """NULL to false reaches every order as it is ingested again."""
    assert _ordenar(ventas, CANCELADA, "covered_by_marketplace = false") == set()
    assert _ordenar(ventas, VIVA, "covered_by_marketplace = false") == set()


def test_a_cancellation_recomputes_it_and_other_status_changes_do_not(ventas) -> None:
    assert _ordenar(ventas, VIVA, "status = 'partially_refunded'") == set()
    assert _ordenar(ventas, VIVA, "status = 'cancelled'") == {VIVA}
    assert _ordenar(ventas, VIVA, "status = 'paid'") == {VIVA}


def test_the_delivery_of_a_cancelled_one_recomputes_it(ventas) -> None:
    entregar = text("UPDATE ml_shipments_ops SET status = :e WHERE shipment_id = :id")
    ventas.execute(entregar, {"e": "delivered", "id": COLECTA_VIVA})
    assert _encoladas(ventas) == set()
    ventas.execute(entregar, {"e": "shipped", "id": COLECTA})
    assert _encoladas(ventas) == set()
    ventas.execute(entregar, {"e": "delivered", "id": COLECTA})
    assert _encoladas(ventas) == {CANCELADA}


def test_mls_return_charge_recomputes_its_sales_as_the_sweep_writes_it(ventas) -> None:
    assert _facturar(ventas, "CDSD", 4990, CANCELADA, VIVA) == {CANCELADA, VIVA}
    # The daily sweep reads the same charge again: nothing changed.
    assert _facturar(ventas, "CDSD", 4990, CANCELADA, VIVA) == set()
    assert _facturar(ventas, "CDSD", 5990, CANCELADA, VIVA) == {CANCELADA, VIVA}
    assert ventas.query(MlBillingCharge).filter_by(detail_id="claims-1").count() == 1


def test_any_other_charge_recomputes_nothing(ventas) -> None:
    assert _facturar(ventas, "CXD", 4990, CANCELADA) == set()
    assert _facturar(ventas, "CXD", 5990, CANCELADA) == set()
