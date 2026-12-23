"""Unit tests for ml_publicar_abm_refresh service guards (Chicho #2777)."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from app.models.precio_ml import PrecioML
from app.models.tb_brand import TBBrand
from app.models.tb_item import TBItem
from app.models.tb_tax_name import TBTaxName
from app.services import ml_publicar_abm_refresh as svc
from app.services.ml_publicar_abm_refresh import (
    ALL_PRICELIST_IDS,
    AbmNotFoundError,
    GbpUpstreamError,
)


def _script_row(**overrides):
    base = {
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
        "item_cost": 999.0,  # must not leak into raw whitelist
    }
    base.update(overrides)
    return base


def _run(db, **kwargs):
    return asyncio.run(svc.refresh_abm_from_gbp(db, **kwargs))


def test_upserts_tb_item_and_reads_matching_prices(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            pl = int(params["pPriceList"])
            item = int(params["pItem"])
            assert item == 1001
            if pl == 4:
                return [
                    {
                        "item_id": 1001,
                        "prli_price_Final_Pesos": 1000,
                        "Cotizacion_Dolar": 1000,
                    }
                ]
            if pl == 12:
                return [
                    {
                        "item_id": 1001,
                        "prli_price_Final_Pesos": 900,
                        "Cotizacion_Dolar": 1000,
                    }
                ]
            return []
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_code="ABM-1001")

    item = db.query(TBItem).filter(TBItem.item_id == 1001).one()
    assert item.item_code == "ABM-1001"
    assert result.brand_desc == "ACME"
    assert result.prices_final_pesos["4"] == 1000.0
    assert result.prices_final_pesos["12"] == 900.0
    assert result.prices_final_pesos["17"] is None
    assert 17 in result.meta["lists_missing"]
    assert result.usd_rate_by_list["4"] == 1000.0
    assert "item_cost" not in result.raw
    assert result.raw["item_code"] == "ABM-1001"
    assert db.query(PrecioML).count() == 0


def test_price_row_wrong_item_id_treated_as_missing(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            # Simulate GBP ignoring pItem and returning another item's price.
            return [
                {
                    "item_id": 9999,
                    "prli_price_Final_Pesos": 50,
                    "Cotizacion_Dolar": 1000,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=1001)

    for pl in ALL_PRICELIST_IDS:
        assert result.prices_final_pesos[str(pl)] is None
    assert set(result.meta["lists_missing"]) == set(ALL_PRICELIST_IDS)
    assert result.meta["lists_ok"] == []


def test_stock_wrong_item_id_returns_none(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()
    called_ops: list[str] = []

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            pl = int(params["pPriceList"])
            if pl == 4:
                return [
                    {
                        "item_id": 1001,
                        "prli_price_Final_Pesos": 10,
                        "Cotizacion_Dolar": 1,
                    }
                ]
            return []
        if params.get("opName") == "ItemStorage_funGetXMLData":
            called_ops.append("stock")
            return [{"item_id": 777, "Stock": 55}]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=1001, include_stock=True)

    assert "stock" in called_ops
    assert result.stock is None


def test_item_code_mismatch_no_upsert(db):
    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row(item_code="OTHER-CODE")]
        raise AssertionError("should not fetch prices after code mismatch")

    with patch.object(svc, "_gbp_get", new=fake_get):
        with pytest.raises(AbmNotFoundError):
            _run(db, item_code="ABM-1001")

    assert db.query(TBItem).filter(TBItem.item_id == 1001).count() == 0


def test_item_id_and_code_mismatch_raises_value_error(db):
    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row(item_code="OTHER")]
        raise AssertionError("should not fetch prices")

    with patch.object(svc, "_gbp_get", new=fake_get):
        with pytest.raises(ValueError, match="mismatch"):
            _run(db, item_id=1001, item_code="ABM-1001")

    assert db.query(TBItem).count() == 0


def test_mirror_resolves_item_code_to_item_id_before_gbp(db):
    """When tb_item already has the ABM, GBP is called by itemID only (not itemCode)."""
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.add(TBItem(comp_id=1, item_id=2467, item_code="721450766192X3", item_desc="Pack"))
    db.commit()
    seen_script: list[dict] = []

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            seen_script.append(dict(params))
            # GBP would return the base sibling first if filtered by fuzzy code — we must
            # not send itemCode when mirror already resolved the id.
            return [
                _script_row(item_id=561, item_code="721450766192"),
                _script_row(item_id=2467, item_code="721450766192X3"),
            ]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 2467,
                    "prli_price_Final_Pesos": 10,
                    "Cotizacion_Dolar": 1,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_code="721450766192X3")

    assert len(seen_script) == 1
    assert seen_script[0].get("itemID") == 2467
    assert "itemCode" not in seen_script[0]
    assert result.item_id == 2467
    assert result.item_code == "721450766192X3"


def test_mirror_item_code_match_is_case_insensitive(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.add(TBItem(comp_id=1, item_id=2467, item_code="Abm-Pack-X3", item_desc="Pack"))
    db.commit()
    seen_script: list[dict] = []

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            seen_script.append(dict(params))
            return [_script_row(item_id=2467, item_code="Abm-Pack-X3")]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 2467,
                    "prli_price_Final_Pesos": 10,
                    "Cotizacion_Dolar": 1,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_code="abm-pack-x3")

    assert seen_script[0].get("itemID") == 2467
    assert result.item_id == 2467
    assert result.item_code == "Abm-Pack-X3"


def test_script_item_code_scan_is_case_insensitive(db):
    """Cold ABM (no mirror): still pick the matching row ignoring case."""
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            assert "itemCode" in params
            return [
                _script_row(item_id=1, item_code="OTHER"),
                _script_row(item_id=1001, item_code="abm-1001"),
            ]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 1001,
                    "prli_price_Final_Pesos": 10,
                    "Cotizacion_Dolar": 1,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_code="ABM-1001")

    assert result.item_id == 1001
    assert result.item_code == "abm-1001"


def test_script_item_by_id_ignores_sibling_rows(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            assert params.get("itemID") == 2467
            return [
                _script_row(item_id=561, item_code="721450766192"),
                _script_row(item_id=2467, item_code="721450766192X3"),
            ]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 2467,
                    "prli_price_Final_Pesos": 10,
                    "Cotizacion_Dolar": 1,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=2467)

    assert result.item_id == 2467
    assert result.item_code == "721450766192X3"


def test_flags_off_skip_stock_and_tax(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()
    seen: list[str] = []

    async def fake_get(client, params):
        label = params.get("strScriptLabel") or params.get("opName")
        seen.append(str(label))
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 1001,
                    "prli_price_Final_Pesos": 1,
                    "Cotizacion_Dolar": 1,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=1001)

    assert "ItemStorage_funGetXMLData" not in seen
    assert "scriptItemTaxes" not in seen
    assert result.stock is None
    assert result.tax_percentage is None


def test_flags_on_call_stock_and_tax(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.add(TBTaxName(comp_id=1, tax_id=3, tax_desc="IVA 21%", tax_percentage=21))
    db.commit()
    seen: list[str] = []

    async def fake_get(client, params):
        label = params.get("strScriptLabel") or params.get("opName")
        seen.append(str(label))
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 1001,
                    "prli_price_Final_Pesos": 1,
                    "Cotizacion_Dolar": 1,
                }
            ]
        if params.get("opName") == "ItemStorage_funGetXMLData":
            return [{"item_id": 1001, "Stock": 12}]
        if params.get("strScriptLabel") == "scriptItemTaxes":
            return [{"item_id": 1001, "tax_id": 3, "comp_id": 1}]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=1001, include_stock=True, include_tax=True)

    assert "ItemStorage_funGetXMLData" in seen
    assert "scriptItemTaxes" in seen
    assert result.stock == 12
    assert result.tax_percentage == 21.0


def test_one_list_timeout_partial_200(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            pl = int(params["pPriceList"])
            if pl == 17:
                raise GbpUpstreamError("timeout", timeout=True)
            return [
                {
                    "item_id": 1001,
                    "prli_price_Final_Pesos": 10,
                    "Cotizacion_Dolar": 1,
                }
            ]
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=1001)

    assert result.prices_final_pesos["4"] == 10.0
    assert result.prices_final_pesos["17"] is None
    assert 17 in result.meta["lists_error"]
    assert 4 in result.meta["lists_ok"]


def test_all_lists_fail_raises_upstream(db):
    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            raise GbpUpstreamError("boom")
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        with pytest.raises(GbpUpstreamError) as exc_info:
            _run(db, item_id=1001)

    assert not exc_info.value.timeout
    assert db.query(TBItem).count() == 0


def test_stock_error_soft_fails_with_prices(db):
    db.add(TBBrand(comp_id=1, brand_id=7, bra_id=7, brand_desc="ACME"))
    db.commit()

    async def fake_get(client, params):
        if params.get("strScriptLabel") == "scriptItem":
            return [_script_row()]
        if params.get("opName") == "PriceListItems_funGetXMLData":
            return [
                {
                    "item_id": 1001,
                    "prli_price_Final_Pesos": 10,
                    "Cotizacion_Dolar": 1,
                }
            ]
        if params.get("opName") == "ItemStorage_funGetXMLData":
            raise GbpUpstreamError("stock down")
        raise AssertionError(params)

    with patch.object(svc, "_gbp_get", new=fake_get):
        result = _run(db, item_id=1001, include_stock=True)

    assert result.prices_final_pesos["4"] == 10.0
    assert result.stock is None
    assert "stock_unavailable" in result.meta.get("soft_errors", [])
