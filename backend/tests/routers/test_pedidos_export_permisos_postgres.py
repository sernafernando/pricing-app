"""Pedidos pendientes (export): the Export tab, with its permission, keeps a real 200 on every route it calls (security,
same class as #2742; the denials and the caller map are in `test_pedidos_export_permisos.py`). On Postgres, as
production (`/pedidos-local` runs DISTINCT ON), so a 500 behind the gate can never pass as "allowed". One active order
seeded; the two syncs are stubbed (they call the ERP). Invented data."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.api.endpoints import pedidos_export_simple
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_customer import TBCustomer
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_pedidos_export_permisos import ENDPOINTS, SOH, llamar

pytestmark = pytest.mark.postgres

COMP, BRA, CUST = 1, 7, 77101


class _ERPRespondio:
    """`httpx.AsyncClient` of the Export 80 sync: answers as the ERP would, without the network."""

    def __init__(self, *a, **k) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a) -> None:
        return None

    async def post(self, url):
        class _R:
            def raise_for_status(self) -> None:
                pass

            def json(self) -> dict:
                return {"registros_obtenidos": 0}

        return _R()


@pytest.fixture(autouse=True)
def _sin_erp(monkeypatch):
    async def _sync_local(days: int) -> None:
        return None

    monkeypatch.setattr(pedidos_export_simple.httpx, "AsyncClient", _ERPRespondio)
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
