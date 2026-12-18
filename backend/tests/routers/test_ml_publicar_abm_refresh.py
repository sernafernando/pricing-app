"""POST /api/integraciones/ml-publicar/abm/refresh — auth, partial prices, no precios_ml PVP writes."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.api.endpoints.ml_publicar_abm import PERMISO_ABM_REFRESH
from app.models.precio_ml import PrecioML
from app.services.ml_publicar_abm_refresh import (
    ALL_PRICELIST_IDS,
    AbmNotFoundError,
    AbmRefreshResult,
    GbpUpstreamError,
    PVP_PRICELIST_IDS,
)


@pytest.fixture
def abm_permiso(rol_admin, grant_permiso):
    grant_permiso(rol_admin, PERMISO_ABM_REFRESH)


def test_requires_auth(client):
    r = client.post("/api/integraciones/ml-publicar/abm/refresh", json={"item_id": 1})
    assert r.status_code == 401


def test_requires_permiso(client, auth_headers):
    r = client.post(
        "/api/integraciones/ml-publicar/abm/refresh",
        headers=auth_headers,
        json={"item_id": 1},
    )
    assert r.status_code == 403


def test_abm_not_found_404(client, admin_auth_headers, abm_permiso):
    with patch(
        "app.api.endpoints.ml_publicar_abm.refresh_abm_from_gbp",
        new=AsyncMock(side_effect=AbmNotFoundError()),
    ):
        r = client.post(
            "/api/integraciones/ml-publicar/abm/refresh",
            headers=admin_auth_headers,
            json={"item_code": "NO-EXISTE"},
        )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ABM_NOT_FOUND"


def test_gbp_timeout_504(client, admin_auth_headers, abm_permiso):
    with patch(
        "app.api.endpoints.ml_publicar_abm.refresh_abm_from_gbp",
        new=AsyncMock(side_effect=GbpUpstreamError("timeout", timeout=True)),
    ):
        r = client.post(
            "/api/integraciones/ml-publicar/abm/refresh",
            headers=admin_auth_headers,
            json={"item_id": 99},
        )
    assert r.status_code == 504
    assert r.json()["error"]["code"] == "GBP_UPSTREAM_TIMEOUT"
    assert r.json()["error"]["message"] == "GBP upstream timeout"


def test_gbp_error_502_generic_message(client, admin_auth_headers, abm_permiso):
    with patch(
        "app.api.endpoints.ml_publicar_abm.refresh_abm_from_gbp",
        new=AsyncMock(side_effect=GbpUpstreamError("GBP upstream error: GET http://gbp-parser:8002/?secret=x")),
    ):
        r = client.post(
            "/api/integraciones/ml-publicar/abm/refresh",
            headers=admin_auth_headers,
            json={"item_id": 99},
        )
    assert r.status_code == 502
    body = r.json()
    assert body["error"]["code"] == "GBP_UPSTREAM_ERROR"
    assert body["error"]["message"] == "GBP upstream error"
    assert "gbp-parser" not in body["error"]["message"]


def test_validation_item_id_must_be_positive(client, admin_auth_headers, abm_permiso):
    r = client.post(
        "/api/integraciones/ml-publicar/abm/refresh",
        headers=admin_auth_headers,
        json={"item_id": 0},
    )
    assert r.status_code == 422


def test_validation_item_code_max_length(client, admin_auth_headers, abm_permiso):
    r = client.post(
        "/api/integraciones/ml-publicar/abm/refresh",
        headers=admin_auth_headers,
        json={"item_code": "A" * 65},
    )
    assert r.status_code == 422


def test_validation_item_code_control_chars(client, admin_auth_headers, abm_permiso):
    r = client.post(
        "/api/integraciones/ml-publicar/abm/refresh",
        headers=admin_auth_headers,
        json={"item_code": "ABM\x00BAD"},
    )
    assert r.status_code == 422


def test_200_partial_without_list_4_and_no_precios_ml_pvp(client, admin_auth_headers, abm_permiso, db):
    prices = {str(pl): (100.0 if pl != 4 else None) for pl in ALL_PRICELIST_IDS}
    result = AbmRefreshResult(
        item_id=42,
        item_code="779000",
        item_desc="Demo",
        brand_id=1,
        brand_desc="Brand",
        dimensions={"weight": 1.0, "volume": None, "wide": 2.0, "large": 3.0, "higth": 4.0},
        images={str(i): None for i in range(1, 11)},
        prices_final_pesos=prices,
        usd_rate_by_list={},
        tax_percentage=None,
        stock=None,
        raw={"item_id": 42, "item_code": "779000"},
        meta={
            "gbp_item_refreshed": True,
            "lists_ok": [pl for pl in ALL_PRICELIST_IDS if pl != 4],
            "lists_missing": [4],
            "lists_error": [],
            "source": "live_gbp",
            "include_stock": False,
            "include_tax": False,
        },
    )
    with patch(
        "app.api.endpoints.ml_publicar_abm.refresh_abm_from_gbp",
        new=AsyncMock(return_value=result),
    ):
        r = client.post(
            "/api/integraciones/ml-publicar/abm/refresh",
            headers=admin_auth_headers,
            json={"item_id": 42},
        )
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["prices_final_pesos"]["4"] is None
    assert 4 in body["meta"]["lists_missing"]
    assert body["stock"] is None
    assert body["tax_percentage"] is None
    assert "usd_rate_by_list" in body
    assert "cotizacion_dolar_by_list" not in body

    pvp_rows = db.query(PrecioML).filter(PrecioML.pricelist_id.in_(PVP_PRICELIST_IDS)).count()
    assert pvp_rows == 0
