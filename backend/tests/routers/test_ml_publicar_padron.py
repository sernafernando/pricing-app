"""GET /api/integraciones/ml-publicar/padron — auth, delta, pagination."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.api.endpoints.ml_publicar_abm import PERMISO_PADRON
from app.models.tb_item import TBItem


@pytest.fixture
def padron_permiso(rol_admin, grant_permiso):
    grant_permiso(rol_admin, PERMISO_PADRON)


def test_requires_auth(client):
    r = client.get("/api/integraciones/ml-publicar/padron")
    assert r.status_code == 401


def test_requires_permiso(client, auth_headers):
    r = client.get("/api/integraciones/ml-publicar/padron", headers=auth_headers)
    assert r.status_code == 403


def test_200_delta_and_pagination(client, admin_auth_headers, padron_permiso, db):
    db.add(
        TBItem(
            comp_id=1,
            item_id=1,
            item_code="OLD",
            item_desc="old",
            item_LastUpdate=datetime(2026, 1, 1),
            item_lastUpdate_byProcess=datetime(2026, 1, 1),
            raw={"item_disabled": "0", "item_not4Sale": "0"},
        )
    )
    db.add(
        TBItem(
            comp_id=1,
            item_id=2,
            item_code="NEW",
            item_desc="new",
            item_LastUpdate=datetime(2026, 6, 1),
            item_lastUpdate_byProcess=datetime(2026, 6, 1),
            raw={"item_disabled": "1", "item_not4Sale": "0", "stock": "3"},
        )
    )
    db.commit()

    r = client.get(
        "/api/integraciones/ml-publicar/padron",
        headers=admin_auth_headers,
        params={"updated_since": "2026-03-01T00:00:00Z", "page": 1, "page_size": 10},
    )
    assert r.status_code == 200, r.text[:400]
    body = r.json()
    assert body["total"] == 1
    assert body["has_more"] is False
    assert body["page"] == 1
    assert body["page_size"] == 10
    item = body["items"][0]
    assert item["item_id"] == 2
    assert item["item_code"] == "NEW"
    assert item["item_disabled"] is True
    assert item["item_not4sale"] is False
    assert item["stock"] == 3.0
    assert "raw" in item


def test_page_size_over_max_422(client, admin_auth_headers, padron_permiso):
    r = client.get(
        "/api/integraciones/ml-publicar/padron",
        headers=admin_auth_headers,
        params={"page_size": 1001},
    )
    assert r.status_code == 422
