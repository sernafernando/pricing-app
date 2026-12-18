"""POST /api/integraciones/ml-publicar/abm/refresh — auth, partial prices, no precios_ml PVP writes."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.api.endpoints.ml_publicar_abm import PERMISO_ABM_REFRESH
from app.models.precio_ml import PrecioML
from app.models.tb_brand import TBBrand
from app.models.tb_item import TBItem
from app.services.ml_publicar_abm_refresh import (
    ALL_PRICELIST_IDS,
    AbmNotFoundError,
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


def test_200_partial_without_list_4_and_no_precios_ml_pvp(client, admin_auth_headers, abm_permiso, db):
    from app.services.ml_publicar_abm_refresh import AbmRefreshResult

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
        cotizacion_dolar_by_list={},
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
    assert body["stock"] is None  # default flags off
    assert body["tax_percentage"] is None

    pvp_rows = db.query(PrecioML).filter(PrecioML.pricelist_id.in_(PVP_PRICELIST_IDS)).count()
    assert pvp_rows == 0


def test_service_upserts_tb_item_and_reads_prices(db):
    """Integration-ish unit: mock gbp-parser HTTP, assert tb_item upsert + price map."""
    import asyncio

    from app.services import ml_publicar_abm_refresh as svc

    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    script_row = {
        "comp_id": 1,
        "item_id": 1001,
        "item_code": "ABM-1001",
        "item_desc": "Widget",
        "brand_id": 7,
        "item_weight": 0.5,
        "item_wide": 1,
        "item_large": 2,
        "item_higth": 3,
        "item_WebSite_url4Image1": "https://img/1.jpg",
    }

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [script_row]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            pl = int(params["pPriceList"])
            item = int(params["pItem"])
            assert item == 1001
            if pl == 4:
                return [{"item_id": 1001, "prli_price_Final_Pesos": 1000, "Cotizacion_Dolar": 1000}]
            if pl == 12:
                return [{"item_id": 1001, "prli_price_Final_Pesos": 900, "Cotizacion_Dolar": 1000}]
            return []
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = asyncio.run(svc.refresh_abm_from_gbp(db, item_code="ABM-1001"))

    item = db.query(TBItem).filter(TBItem.item_id == 1001).one()
    assert item.item_code == "ABM-1001"
    assert item.item_wide is not None
    assert result.brand_desc == "ACME"
    assert result.prices_final_pesos["4"] == 1000.0
    assert result.prices_final_pesos["12"] == 900.0
    assert result.prices_final_pesos["17"] is None
    assert 17 in result.meta["lists_missing"]
    assert db.query(PrecioML).count() == 0
