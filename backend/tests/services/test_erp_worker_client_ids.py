"""ERPWorkerClient getters filter by an ID of 0 instead of dropping it.

With a truthiness check (`if brand_id:`) an ID of 0 fell through to an
unfiltered call and the gbp-parser returned the whole table. Every ID filter
is checked against None, so 0 is sent like any other ID and an omitted ID
still sends no filter.

No pytest-asyncio in this project: coroutines run through `asyncio.run(...)`.
`_fetch` is mocked, so no request leaves the test.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.services.erp_worker_client import ERPWorkerClient

# (getter, kwarg, script label, ERP param)
ID_FILTERS = [
    ("get_brands", "brand_id", "scriptBrand", "brandID"),
    ("get_categories", "cat_id", "scriptCategory", "catID"),
    ("get_subcategories", "cat_id", "scriptSubCategory", "catID"),
    ("get_subcategories", "subcat_id", "scriptSubCategory", "subCatID"),
    ("get_items", "brand_id", "scriptItem", "brandID"),
    ("get_items", "cat_id", "scriptItem", "catID"),
    ("get_items", "subcat_id", "scriptItem", "subCatID"),
    ("get_items", "item_id", "scriptItem", "itemID"),
    ("get_tax_names", "tax_id", "scriptTaxName", "taxID"),
    ("get_item_taxes", "tax_id", "scriptItemTaxes", "taxID"),
    ("get_item_taxes", "item_id", "scriptItemTaxes", "itemID"),
    ("get_suppliers", "supp_id", "scriptSupplier", "suppID"),
    ("get_customers", "cust_id", "scriptCustomer", "custID"),
    ("get_customers", "from_cust_id", "scriptCustomer", "fromCustID"),
    ("get_customers", "to_cust_id", "scriptCustomer", "toCustID"),
    ("get_branches", "bra_id", "scriptBranch", "braID"),
    ("get_salesmen", "sm_id", "scriptSalesman", "smID"),
    ("get_salesmen", "from_sm_id", "scriptSalesman", "fromSmID"),
    ("get_salesmen", "to_sm_id", "scriptSalesman", "toSmID"),
    ("get_document_files", "df_id", "scriptDocumentFile", "dfID"),
    ("get_document_files", "bra_id", "scriptDocumentFile", "braID"),
    ("get_fiscal_classes", "fc_id", "scriptFiscalClass", "fcID"),
    ("get_tax_number_types", "tnt_id", "scriptTaxNumberType", "tntID"),
    ("get_states", "country_id", "scriptState", "countryID"),
    ("get_states", "state_id", "scriptState", "stateID"),
]

GETTERS = sorted({(getter, script) for getter, _, script, _ in ID_FILTERS})


def _call(getter: str, **kwargs):
    client = ERPWorkerClient()
    fetch = AsyncMock(return_value=[{"ok": True}])
    with patch.object(client, "_fetch", fetch):
        result = asyncio.run(getattr(client, getter)(**kwargs))
    return fetch, result


@pytest.mark.parametrize("getter,kwarg,script,param", ID_FILTERS)
def test_id_zero_is_sent_as_a_filter(getter, kwarg, script, param):
    fetch, result = _call(getter, **{kwarg: 0})

    fetch.assert_awaited_once_with(script, {param: 0})
    assert result == [{"ok": True}]


@pytest.mark.parametrize("getter,kwarg,script,param", ID_FILTERS)
def test_non_zero_id_is_sent_as_a_filter(getter, kwarg, script, param):
    fetch, _ = _call(getter, **{kwarg: 69})

    fetch.assert_awaited_once_with(script, {param: 69})


@pytest.mark.parametrize("getter,script", GETTERS)
def test_omitted_ids_send_no_filter(getter, script):
    fetch, _ = _call(getter)

    fetch.assert_awaited_once_with(script, {})


def test_get_items_keeps_code_and_date_filters():
    from datetime import date

    fetch, _ = _call("get_items", item_id=0, item_code="NB-DEMO-14", last_update=date(2026, 12, 1))

    fetch.assert_awaited_once_with("scriptItem", {"itemID": 0, "itemCode": "NB-DEMO-14", "lastUpdate": "2026-12-01"})
