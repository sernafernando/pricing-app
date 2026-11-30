"""`GET /api/tienda-nube/ordenes/clientes-reporte` (tn-ventas-directo L60b, design §8): how the TN orders matched our
customers, counts only (no customer data), for administrators only. Postgres test database (`_pg_app`)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.tn_order import TnOrder
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres

URL = "/api/tienda-nube/ordenes/clientes-reporte"


def test_an_admin_gets_the_counts(client, db, admin_auth_headers) -> None:
    db.add(
        TnOrder(
            tn_order_id=1,
            number=1,
            tn_updated_at=datetime(2026, 11, 30, tzinfo=UTC),
            raw={},
            cliente_match_source="none",
        )
    )
    db.flush()

    resp = client.get(URL, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "ordenes": 1,
        "sin_intentar": 0,
        "por_fuente": {"doc": 0, "doc_cuit_dni": 0, "email": 0, "phone": 0, "none": 1, "ambiguo": 0, "error": 0},
        "clientes_vinculados": 0,
        "clientes_inactivos": 0,
        "ordenes_cliente_inactivo": 0,
    }


def test_a_non_admin_is_refused(client, auth_headers) -> None:
    assert client.get(URL, headers=auth_headers).status_code == 403
