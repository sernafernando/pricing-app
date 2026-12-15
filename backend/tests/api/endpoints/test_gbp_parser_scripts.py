"""`/api/gbp-parser` runs only the GBP scripts it knows (cargador-clientes S5: "Before any GBP write, close the
`strScriptLabel` passthrough").

Scripts run ONLY through the allow-listed `strScriptLabel` branch: `opName=wsGBPScriptExecute4Dataset` is refused
(verify #2715 probe). Every value pasted into a SOAP body, in every branch, is escaped as XML text.

Before, any `strScriptLabel` was forwarded to `wsGBPScriptExecute4Dataset`, even one outside `SCRIPT_CONFIG`, and the
parameters went into the SOAP body unescaped. Now an unknown script is a 400 and GBP is never called; a known one
gets only its allowed parameters, escaped as XML text. No real GBP call: the SOAP functions are replaced.
"""

from __future__ import annotations

import pytest

from app.api.deps import get_user_or_localhost
from app.api.endpoints import gbp_parser
from app.main import app


@pytest.fixture()
def llamadas(monkeypatch, client):
    """The SOAP bodies the endpoint would send to GBP."""
    enviados: list[dict] = []

    async def _auth() -> str:
        return "token-inventado"

    async def _soap(soap_body: str, soap_action: str, token: str, timeout: float = 300.0) -> str:
        enviados.append({"body": soap_body, "action": soap_action, "timeout": timeout})
        return "<wsGBPScriptExecute4DatasetResult>[]</wsGBPScriptExecute4DatasetResult>"

    monkeypatch.setattr(gbp_parser, "authenticate_user", _auth)
    monkeypatch.setattr(gbp_parser, "call_soap_service", _soap)
    monkeypatch.setitem(gbp_parser._token_cache, "token", None)
    app.dependency_overrides[get_user_or_localhost] = lambda: None
    yield enviados
    app.dependency_overrides.pop(get_user_or_localhost, None)


@pytest.mark.parametrize(
    "label",
    ["scriptQueNoExiste", "scriptPaymentTerms", "scriptBrand</strScriptLabel><x>", "SCRIPTBRAND", " scriptBrand"],
)
def test_an_unknown_script_is_refused_and_gbp_is_never_called(client, llamadas, label: str) -> None:
    respuesta = client.post("/api/gbp-parser", json={"strScriptLabel": label, "brandID": 1})

    assert respuesta.status_code == 400
    assert "Script no permitido" in respuesta.text
    assert llamadas == []


def test_an_unknown_script_is_refused_by_get_too(client, llamadas) -> None:
    respuesta = client.get("/api/gbp-parser", params={"strScriptLabel": "scriptQueNoExiste"})

    assert respuesta.status_code == 400
    assert llamadas == []


def test_a_known_script_runs_with_only_its_allowed_parameters(client, llamadas) -> None:
    respuesta = client.post(
        "/api/gbp-parser", json={"strScriptLabel": "scriptBrand", "brandID": 7, "otroParametro": "x"}
    )

    assert respuesta.status_code == 200
    assert len(llamadas) == 1
    assert llamadas[0]["action"] == "http://microsoft.com/webservices/wsGBPScriptExecute4Dataset"
    assert "<strScriptLabel>scriptBrand</strScriptLabel>" in llamadas[0]["body"]
    assert '<strJSonParameters>{"brandID": 7}</strJSonParameters>' in llamadas[0]["body"]


def test_parameter_values_are_escaped_as_xml_text(client, llamadas) -> None:
    """A value can no longer close the tag and add SOAP elements of its own."""
    valor = "</strJSonParameters><Customers_setNEWCustomer>&"
    respuesta = client.post("/api/gbp-parser", json={"strScriptLabel": "scriptMLUsersData", "nickname": valor})

    assert respuesta.status_code == 200
    cuerpo = llamadas[0]["body"]
    assert "<Customers_setNEWCustomer>" not in cuerpo
    assert cuerpo.count("</strJSonParameters>") == 1
    assert "&lt;/strJSonParameters&gt;&lt;Customers_setNEWCustomer&gt;&amp;" in cuerpo


def test_the_heavy_script_keeps_its_longer_timeout(client, llamadas) -> None:
    client.post("/api/gbp-parser", json={"strScriptLabel": "scriptAgeing", "fromDate": "2026-12-01"})

    assert llamadas[0]["timeout"] == 600.0


def test_every_script_the_backend_calls_is_allowed() -> None:
    """The labels Pricing's own code sends (sync scripts, the ERP worker client) are all in the allowlist."""
    usados = {
        "scriptBrand",
        "scriptCategory",
        "scriptSubCategory",
        "scriptItem",
        "scriptCustomer",
        "scriptCommercial",
        "scriptSaleOrderHeader",
        "scriptSaleOrderDetail",
        "scriptItemTransactionSerials",
        "scriptAgeing",
        "mlidToSheets",
        "serialToSheets",
    }
    assert usados <= set(gbp_parser.SCRIPT_CONFIG)


_INYECCION = "scriptBrand</strScriptLabel><strScriptLabel>scriptQueNoExiste"


@pytest.mark.parametrize(
    "cuerpo",
    [
        # The verify probe: a script run through opName, with a second <strScriptLabel> injected.
        {"opName": "wsGBPScriptExecute4Dataset", "strScriptLabel": None, "strJSonParameters": _INYECCION},
        {"opName": "wsGBPScriptExecute4Dataset", "strJSonParameters": _INYECCION},
        {"opName": "wsGBPScriptExecute4Dataset", "strJSonParameters": "{}"},
    ],
)
def test_a_script_through_opname_is_refused_and_gbp_is_never_called(client, llamadas, cuerpo: dict) -> None:
    cuerpo = {k: v for k, v in cuerpo.items() if v is not None}
    respuesta = client.post("/api/gbp-parser", json=cuerpo)

    assert respuesta.status_code == 400
    assert llamadas == []


def test_a_script_through_opname_is_refused_by_get_too(client, llamadas) -> None:
    respuesta = client.get(
        "/api/gbp-parser", params={"opName": "wsGBPScriptExecute4Dataset", "strJSonParameters": _INYECCION}
    )

    assert respuesta.status_code == 400
    assert llamadas == []


def test_an_unknown_operation_is_still_refused(client, llamadas) -> None:
    respuesta = client.post("/api/gbp-parser", json={"opName": "Customers_setNEWCustomer", "pname": "x"})

    assert respuesta.status_code == 400
    assert llamadas == []


def test_operation_values_are_escaped_as_xml_text(client, llamadas) -> None:
    """The operations in use (ItemStorage, PriceListItems) keep working; a value can't add SOAP elements."""
    respuesta = client.post(
        "/api/gbp-parser",
        json={"opName": "ItemStorage_funGetXMLData", "intStor_id": "1</intStor_id><intItem_id>2", "intItem_id": 5},
    )

    assert respuesta.status_code == 200
    cuerpo = llamadas[0]["body"]
    assert "<intStor_id>1&lt;/intStor_id&gt;&lt;intItem_id&gt;2</intStor_id>" in cuerpo
    assert cuerpo.count("<intItem_id>") == 1
    assert "<intItem_id>5</intItem_id>" in cuerpo


def test_a_missing_operation_parameter_still_goes_as_minus_one(client, llamadas) -> None:
    client.post("/api/gbp-parser", json={"opName": "PriceListItems_funGetXMLData", "pPriceList": 4})

    assert "<pPriceList>4</pPriceList>" in llamadas[0]["body"]
    assert "<pItem>-1</pItem>" in llamadas[0]["body"]


def test_the_export_id_is_escaped_as_xml_text(client, llamadas) -> None:
    respuesta = client.post("/api/gbp-parser", json={"intExpgr_id": "7</intExpgr_id><x>"})

    assert respuesta.status_code == 200
    cuerpo = llamadas[0]["body"]
    assert "<intExpgr_id>7&lt;/intExpgr_id&gt;&lt;x&gt;</intExpgr_id>" in cuerpo
    assert "<x>" not in cuerpo
