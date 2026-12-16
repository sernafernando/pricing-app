"""Reading GBP's TN links with the JSON-format script `scriptTiendaNubeItems` (tn-vinculaciones S1).

The script runs through `gbp_parser`'s SOAP helpers, replaced here: no network; it never goes through the HTTP endpoint. Values may arrive as native JSON
types or as strings; an unexpected answer is a clear error, never a silent empty import.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal

import pytest

from app.api.endpoints import gbp_parser
from app.services.tn_vinculaciones import gbp
from app.services.tn_vinculaciones.gbp import ErrorLecturaGbp, RelacionGbp, leer_relaciones_gbp


def fila(**cambios) -> dict:
    base = {
        "comp_id": 1,
        "tn_id": 1,
        "item_id": 3003,
        "tnr_disabled": False,
        "tnr_id": 279534381,
        "tnr_variationID": 1249688733,
        "tnr_relationID": 77,
        "tnr_lastPrice": 0,
        "tnr_lastPromotionalPrice": 0,
        "tnr_lastStock": 0,
        "tnr_lastExchange": 0,
        "tnr_LastUpdate": "2025-07-02T10:11:12.347",
        "tnr_force2Update": False,
        "tnr_lastExecError": False,
        "tnr_LastErrorDescription": '{"id": 1}',
        "item_id4ABM": 3003,
    }
    return {**base, **cambios}


@pytest.fixture()
def soap(monkeypatch: pytest.MonkeyPatch):
    """Replace the SOAP helpers: `respuestas` are the XML answers in order; `enviados` the calls made."""
    estado = {"respuestas": [], "enviados": [], "auth": 0}

    async def _auth() -> str:
        estado["auth"] += 1
        return f"token-{estado['auth']}"

    async def _soap(soap_body: str, soap_action: str, token: str, timeout: float = 300.0) -> str:
        estado["enviados"].append({"body": soap_body, "action": soap_action, "token": token, "timeout": timeout})
        return estado["respuestas"].pop(0)

    monkeypatch.setattr(gbp_parser, "authenticate_user", _auth)
    monkeypatch.setattr(gbp_parser, "call_soap_service", _soap)
    monkeypatch.setitem(gbp_parser._token_cache, "token", None)
    return estado


def resultado(datos) -> str:
    texto = json.dumps(datos).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"<wsGBPScriptExecute4DatasetResult>{texto}</wsGBPScriptExecute4DatasetResult>"


def leer(**kwargs) -> list[RelacionGbp]:
    """No pytest-asyncio in this repo: drive the coroutine with `asyncio.run`."""
    return asyncio.run(leer_relaciones_gbp(**kwargs))


def test_parses_native_json_values(soap) -> None:
    soap["respuestas"] = [resultado([fila(tnr_lastPrice=1500.5, tnr_lastStock=3, tnr_disabled=True)])]

    relaciones = leer()

    assert relaciones == [
        RelacionGbp(
            tn_product_id=279534381,
            tn_variant_id=1249688733,
            gbp_relation_id=77,
            item_id=3003,
            last_price=Decimal("1500.5"),
            last_promo=Decimal("0"),
            last_stock=Decimal("3"),
            last_update=datetime(2025, 7, 2, 10, 11, 12, 347000),
            disabled=True,
        )
    ]
    enviado = soap["enviados"][0]
    assert enviado["action"] == "http://microsoft.com/webservices/wsGBPScriptExecute4Dataset"
    assert "<strScriptLabel>scriptTiendaNubeItems</strScriptLabel>" in enviado["body"]
    assert "<strJSonParameters>{}</strJSonParameters>" in enviado["body"]
    assert enviado["timeout"] == gbp.TIMEOUT_SEGUNDOS == 120.0


def test_parses_string_values(soap) -> None:
    soap["respuestas"] = [
        resultado(
            [
                fila(
                    item_id="3003",
                    tnr_id="279534381",
                    tnr_variationID="1249688733",
                    tnr_relationID="77",
                    tnr_lastPrice="237252.07",
                    tnr_lastPromotionalPrice="0.00",
                    tnr_lastStock="2.0000",
                    tnr_disabled="True",
                    tnr_LastUpdate=None,
                ),
                fila(tnr_variationID=1, tnr_disabled="0"),
            ]
        )
    ]

    primera, segunda = leer()

    assert (primera.item_id, primera.tn_variant_id, primera.gbp_relation_id) == (3003, 1249688733, 77)
    assert (primera.last_price, primera.last_promo, primera.last_stock) == (
        Decimal("237252.07"),
        Decimal("0.00"),
        Decimal("2.0000"),
    )
    assert primera.disabled is True and primera.last_update is None
    assert segunda.disabled is False


def test_one_item_sends_its_id_as_json(soap) -> None:
    soap["respuestas"] = [resultado([fila()])]

    leer(item_id=3003)

    assert '<strJSonParameters>{"itemID": 3003}</strJSonParameters>' in soap["enviados"][0]["body"]


def test_an_expired_token_is_renewed_once(soap) -> None:
    soap["respuestas"] = ["<x>TOKEN Expired</x>", resultado([fila()])]

    relaciones = leer()

    assert len(relaciones) == 1
    assert [e["token"] for e in soap["enviados"]] == ["token-1", "token-2"]


def test_an_empty_answer_is_an_empty_list(soap) -> None:
    soap["respuestas"] = ["<wsGBPScriptExecute4DatasetResult></wsGBPScriptExecute4DatasetResult>"]

    assert leer(item_id=1) == []


@pytest.mark.parametrize(
    "respuesta",
    [
        "<html>Service Unavailable</html>",
        resultado({"tnr_id": 1}),
        resultado([1, 2]),
        resultado([fila(tnr_variationID=None)]),
        resultado([fila(item_id="abc")]),
        resultado([fila(tnr_lastPrice="caro")]),
        resultado([fila(tnr_disabled="quizas")]),
    ],
)
def test_an_unexpected_shape_is_a_clear_error(soap, respuesta: str) -> None:
    soap["respuestas"] = [respuesta]

    with pytest.raises(ErrorLecturaGbp, match="scriptTiendaNubeItems"):
        leer()


def test_the_script_is_in_the_gbp_parser_allowlist() -> None:
    assert gbp_parser.SCRIPT_CONFIG["scriptTiendaNubeItems"] == ["itemID"]
