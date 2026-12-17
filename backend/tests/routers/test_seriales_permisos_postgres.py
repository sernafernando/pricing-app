"""Seriales: each screen that calls a traza or messages endpoint keeps a real 200 with its permission (security, same
class as #2742; the denials are in `test_seriales_permisos.py`). On Postgres, as production: the traza handlers run
Postgres-only SQL, so a 500 behind the gate can never pass as "allowed". Each case seeds the minimal row its lookup
needs. Invented data; ML and gbp-parser are never called."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

import pytest

import app.routers.seriales_messages as seriales_messages
from app.models.commercial_transaction import CommercialTransaction
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_customer import TBCustomer
from app.models.tb_item_serials import TbItemSerial
from app.models.tb_sale_order_serial import TbSaleOrderSerial
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_seriales_permisos import ENDPOINTS, _SinML

pytestmark = pytest.mark.postgres

COMP, BRA, CUST, SOH, ML = 1, 7, 71001, 971001, "2000000000001"
CREADO = datetime(2026, 10, 5, 10, 0)


@pytest.fixture(autouse=True)
def _sin_red(monkeypatch):
    monkeypatch.setattr(seriales_messages.httpx, "Client", _SinML)
    with (
        patch("app.routers.seriales_traza._fetch_claims_by_order_ids", return_value=[]),
        patch("app.routers.seriales_traza_ml._fetch_claims_by_order_ids", return_value=[]),
        patch("app.routers.seriales_traza_ml._fetch_webhook_previews", return_value=[]),
    ):
        yield


@pytest.fixture()
def datos(db) -> None:
    """One customer with an order, a serial, an invoice and an ML sale: every lookup finds something."""
    db.add(
        TBCustomer(
            comp_id=COMP,
            cust_id=CUST,
            cust_name="Cliente Inventado",
            cust_taxnumber="20111111112",
            cust_mercadolibrenickname="COMPRADOR_INVENTADO",
        )
    )
    db.add(SaleOrderHeader(comp_id=COMP, bra_id=BRA, soh_id=SOH, soh_cd=CREADO, soh_total=Decimal("100"), cust_id=CUST))
    db.add(
        CommercialTransaction(
            ct_transaction=990001,
            comp_id=COMP,
            bra_id=BRA,
            cust_id=CUST,
            ct_kindOf="FV",
            ct_pointOfSale=1,
            ct_docNumber="00000001",
        )
    )
    db.add(
        TbItemSerial(comp_id=COMP, is_id=1, bra_id=BRA, is_serial="SN-INVENTADO-1", item_id=11, ct_transaction=990001)
    )
    db.add(TbSaleOrderSerial(comp_id=COMP, bra_id=BRA, sose_id=1, is_id=1, soh_id=SOH))
    db.add(
        MercadoLibreOrderHeader(
            comp_id=COMP, mlo_id=972001, mlo_cd=CREADO, mlo_status="paid", mlorder_id=ML, ml_pack_id=ML, mlbra_id=BRA
        )
    )
    db.add(MercadoLibreOrderShipping(mlm_id=972001, comp_id=COMP, mlo_id=972001, mlshippingid=ML))
    db.flush()


@pytest.mark.parametrize("url, permiso", [(u, p) for u, permisos in ENDPOINTS for p in permisos])
def test_each_screen_that_calls_it_gets_a_real_answer(
    client, auth_headers, rol_ventas, grant_permiso, datos, url, permiso
):
    grant_permiso(rol_ventas, permiso)
    r = client.get(url.replace("traza/cliente/123", f"traza/cliente/{CUST}"), headers=auth_headers)
    assert r.status_code == 200, (url, permiso, r.status_code, r.text[:300])
