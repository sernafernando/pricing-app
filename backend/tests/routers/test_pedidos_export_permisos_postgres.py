"""Pedidos pendientes (export): the Export tab, with its permission, keeps a real 200 on every route it calls (security,
same class as #2742; the denials and the caller map are in `test_pedidos_export_permisos.py`). On Postgres, as
production (`/pedidos-local` runs DISTINCT ON), so a 500 behind the gate can never pass as "allowed". One active order
seeded; the sync is stubbed (it calls the ERP). Invented data."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_customer import TBCustomer
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_pedidos_export_permisos import ENDPOINTS, SOH, llamar

pytestmark = pytest.mark.postgres

COMP, BRA, CUST = 1, 7, 77101


@pytest.fixture(autouse=True)
def _sin_erp(monkeypatch):
    async def _sync_local(days: int, budget: object) -> None:
        return None

    monkeypatch.setattr("app.scripts.sync_sale_orders_all.main_async", _sync_local)


@pytest.fixture()
def pedido(db) -> None:
    db.add(TBCustomer(comp_id=COMP, cust_id=CUST, cust_name="Cliente Inventado"))
    db.add(
        SaleOrderHeader(
            comp_id=COMP,
            bra_id=BRA,
            soh_id=SOH,
            soh_cd=datetime.now() - timedelta(days=1),
            ssos_id=20,
            soh_total=Decimal("100"),
            cust_id=CUST,
            export_id=80,
            export_activo=True,
        )
    )
    db.commit()


@pytest.mark.parametrize("metodo, url, body", ENDPOINTS)
def test_the_export_tab_gets_a_real_answer(client, auth_headers, rol_ventas, grant_permiso, pedido, metodo, url, body):
    grant_permiso(rol_ventas, "pedidos.ver_pendientes")
    r = llamar(client, auth_headers, metodo, url, body, SOH)
    assert r.status_code == 200, (metodo, url, r.status_code, r.text[:300])
