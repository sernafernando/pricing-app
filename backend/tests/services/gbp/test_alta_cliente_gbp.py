"""The GBP write adapter for new customers: `Customers_setNEWCustomer` (cargador-clientes S5, S7).

GBP gives the customer its number (S7). The adapter tells three outcomes apart, because a customer must never be
created twice in GBP:
- a positive result is the new cust_id;
- a result of 0 or less (GBP answers -4 when it cannot create) means GBP refused: nothing was created;
- a timeout, a transport error or an answer without a result means it is unknown whether GBP created it: the adapter
  never retries that by itself.
An expired token is the one case retried: GBP did not run the call.

The write is off unless `GBP_ALTA_CLIENTES_HABILITADA` is on. No real GBP call here; every customer is invented.
"""

from __future__ import annotations

import asyncio
import re
import secrets

import httpx
import pytest

from app.api.endpoints import gbp_parser
from app.core.config import settings
from app.services.gbp import clientes as gbp_clientes
from app.services.gbp.credencial import CredencialGbp
from app.services.gbp.clientes import (
    AltaClienteGbp,
    GbpAltaIncierta,
    GbpAltaRechazada,
    GbpEscrituraDeshabilitada,
    crear_cliente_gbp,
)

# The WS user of the chosen seller (gbp-ws-vendedores): GBP gives the new customer that user's seller.
CRED = CredencialGbp(usuario="ws-vendedor-7", password=secrets.token_urlsafe(12))
_RESULT = "<Customers_setNEWCustomerResult>{}</Customers_setNEWCustomerResult>"


def _alta(**cambios) -> AltaClienteGbp:
    datos = {
        "nombre": "Cliente Inventado",
        "documento_tipo": "DNI",
        "documento": "12345678",
        "condicion_fiscal_id": 2,
        "provincia_id": 54001,
        "direccion": "Calle Falsa 123",
        "localidad": "Ciudad Inventada",
        "codigo_postal": "1000",
        "email": "cliente@example.com",
        "telefono": "1100000000",
    }
    datos.update(cambios)
    return AltaClienteGbp(**datos)


def _campos(cuerpo: str) -> list[tuple[str, str]]:
    interior = re.search(r"<Customers_setNEWCustomer [^>]*>(.*)</Customers_setNEWCustomer>", cuerpo, re.S).group(1)
    return re.findall(r"<(p\w+)>(.*?)</\1>", interior, re.S)


@pytest.fixture()
def gbp(monkeypatch):
    """A fake GBP: `respuestas` is what each call answers (a string, or an exception to raise)."""
    estado = {"respuestas": [], "llamadas": [], "autenticaciones": 0, "credenciales_login": [], "login": None}

    async def _auth(credencial=None) -> str:
        estado["autenticaciones"] += 1
        estado["credenciales_login"].append(credencial)
        if estado["login"] is not None:
            raise estado["login"]
        return f"token-{estado['autenticaciones']}"

    async def _soap(soap_body: str, soap_action: str, token: str, timeout: float = 300.0, credencial=None) -> str:
        estado["llamadas"].append({"body": soap_body, "action": soap_action, "token": token, "credencial": credencial})
        respuesta = estado["respuestas"].pop(0)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    monkeypatch.setattr(gbp_parser, "authenticate_user", _auth)
    monkeypatch.setattr(gbp_parser, "call_soap_service", _soap)
    # The general user's cached token must never be used for a create: it belongs to another GBP user.
    monkeypatch.setitem(gbp_parser._token_cache, "token", "token-general")
    monkeypatch.setattr(gbp_parser, "_tokens_ws", {})
    monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", True)
    return estado


def test_a_positive_result_is_the_new_cust_id(gbp) -> None:
    gbp["respuestas"] = [_RESULT.format(427774)]

    assert asyncio.run(crear_cliente_gbp(_alta(), CRED)) == 427_774
    assert len(gbp["llamadas"]) == 1
    assert gbp["llamadas"][0]["action"] == "http://microsoft.com/webservices/Customers_setNEWCustomer"


def test_the_fourteen_parameters_go_in_the_wsdl_order(gbp) -> None:
    gbp["respuestas"] = [_RESULT.format(427774)]

    asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert _campos(gbp["llamadas"][0]["body"]) == [
        ("pname", "Cliente Inventado"),
        ("pcountry", "54"),
        ("pstate", "54001"),
        ("paddress", "Calle Falsa 123"),
        ("pcity", "Ciudad Inventada"),
        ("pzip", "1000"),
        ("pfiscalclass", "2"),
        ("ptaxnumbertype", "5"),
        ("ptaxnumber", "12345678"),
        ("pemail", "cliente@example.com"),
        ("pphone", "1100000000"),
        ("pnickname", ""),
        ("ppass1", ""),
        ("ppass2", ""),
    ]


@pytest.mark.parametrize(("tipo", "codigo"), [("DNI", "5"), ("CUIT", "1"), ("CUIL", "2")])
def test_the_document_kind_maps_to_the_gbp_code(gbp, tipo: str, codigo: str) -> None:
    gbp["respuestas"] = [_RESULT.format(427774)]

    asyncio.run(crear_cliente_gbp(_alta(documento_tipo=tipo, documento="20123456789"), CRED))

    assert dict(_campos(gbp["llamadas"][0]["body"]))["ptaxnumbertype"] == codigo


def test_optional_fields_left_out_go_empty(gbp) -> None:
    """S2: only name and document are required."""
    gbp["respuestas"] = [_RESULT.format(427774)]

    asyncio.run(
        crear_cliente_gbp(
            _alta(provincia_id=None, direccion=None, localidad=None, codigo_postal=None, email=None, telefono=None),
            CRED,
        )
    )

    campos = dict(_campos(gbp["llamadas"][0]["body"]))
    assert [campos[c] for c in ("pstate", "paddress", "pcity", "pzip", "pemail", "pphone")] == [""] * 6


def test_values_are_escaped_as_xml_text(gbp) -> None:
    gbp["respuestas"] = [_RESULT.format(427774)]

    asyncio.run(crear_cliente_gbp(_alta(nombre="A & B </pname><pcountry>1", direccion="<b>"), CRED))

    cuerpo = gbp["llamadas"][0]["body"]
    assert "<pname>A &amp; B &lt;/pname&gt;&lt;pcountry&gt;1</pname>" in cuerpo
    assert "<paddress>&lt;b&gt;</paddress>" in cuerpo
    assert cuerpo.count("<pcountry>") == 1


@pytest.mark.parametrize("resultado", ["-4", "0", "-1"])
def test_a_result_of_zero_or_less_is_a_refusal(gbp, resultado: str) -> None:
    gbp["respuestas"] = [_RESULT.format(resultado)]

    with pytest.raises(GbpAltaRechazada) as error:
        asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert error.value.codigo == int(resultado)
    assert len(gbp["llamadas"]) == 1


@pytest.mark.parametrize(
    "falla",
    [
        httpx.ReadTimeout("timeout"),
        httpx.ConnectError("caido"),
        "<soap:Fault><faultstring>Server was unable to process request</faultstring></soap:Fault>",
        "<html>502 Bad Gateway</html>",
        _RESULT.format("abc"),
    ],
)
def test_an_unknown_outcome_is_uncertain_and_never_retried(gbp, falla) -> None:
    """GBP may have created the customer: retrying could create it twice (S7)."""
    gbp["respuestas"] = [falla, _RESULT.format(427774)]

    with pytest.raises(GbpAltaIncierta):
        asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert len(gbp["llamadas"]) == 1


def test_an_expired_token_is_renewed_and_the_call_made_once_more(gbp) -> None:
    gbp["respuestas"] = ["<faultstring>TOKEN Expired</faultstring>", _RESULT.format(427775)]

    assert asyncio.run(crear_cliente_gbp(_alta(), CRED)) == 427_775
    assert [llamada["token"] for llamada in gbp["llamadas"]] == ["token-1", "token-2"]


def test_a_second_expired_token_is_a_refusal_not_a_loop(gbp) -> None:
    gbp["respuestas"] = ["<faultstring>TOKEN Expired</faultstring>"] * 2

    with pytest.raises(GbpAltaRechazada):
        asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert len(gbp["llamadas"]) == 2


def test_the_write_is_off_unless_enabled(gbp, monkeypatch) -> None:
    monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", False)

    with pytest.raises(GbpEscrituraDeshabilitada):
        asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert gbp["llamadas"] == [] and gbp["autenticaciones"] == 0


def test_the_write_is_off_by_default() -> None:
    from app.core.config import Settings

    assert Settings.model_fields["GBP_ALTA_CLIENTES_HABILITADA"].default is False


@pytest.mark.parametrize(
    "cambios",
    [
        {"nombre": "  "},
        {"documento": ""},
        {"documento": "12.345.678"},
        {"documento": "١٢٣٤٥٦٧٨"},
        {"documento": "１２３"},
        {"documento_tipo": "PASAPORTE"},
        {"condicion_fiscal_id": 0},
    ],
)
def test_an_invalid_customer_never_reaches_gbp(gbp, cambios: dict) -> None:
    """S3: never without a document. The caller normalizes it to digits; the adapter refuses anything else."""
    with pytest.raises(ValueError):
        asyncio.run(crear_cliente_gbp(_alta(**cambios), CRED))

    assert gbp["llamadas"] == []


def test_the_log_carries_no_personal_data(gbp, caplog) -> None:
    gbp["respuestas"] = [_RESULT.format(427774)]

    with caplog.at_level("INFO", logger=gbp_clientes.logger.name):
        asyncio.run(crear_cliente_gbp(_alta(), CRED))

    texto = caplog.text
    assert "427774" in texto
    for dato in ("Cliente Inventado", "12345678", "cliente@example.com", "1100000000", "Calle Falsa"):
        assert dato not in texto


# --- the seller's WS user (gbp-ws-vendedores S1, S7) -----------------------------------------------------------------


def test_the_login_and_the_call_use_the_sellers_ws_user_never_the_general_token(gbp) -> None:
    gbp["respuestas"] = [_RESULT.format(427774)]

    assert asyncio.run(crear_cliente_gbp(_alta(), CRED)) == 427_774

    assert gbp["credenciales_login"] == [CRED]
    assert gbp["llamadas"][0]["token"] == "token-1"
    assert gbp["llamadas"][0]["credencial"] == CRED


def test_the_sellers_cached_token_is_reused(gbp, monkeypatch) -> None:
    monkeypatch.setattr(gbp_parser, "token_de", lambda credencial: "token-vendedor" if credencial == CRED else None)
    gbp["respuestas"] = [_RESULT.format(427774)]

    asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert gbp["autenticaciones"] == 0
    assert gbp["llamadas"][0]["token"] == "token-vendedor"


def test_an_expired_token_is_renewed_with_the_same_ws_user(gbp) -> None:
    gbp["respuestas"] = ["TOKEN Expired", _RESULT.format(427775)]

    asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert gbp["credenciales_login"] == [CRED, CRED]


@pytest.mark.parametrize(
    "falla",
    [gbp_parser.GbpLoginFallido(), httpx.ConnectTimeout("lento")],
    ids=["refused", "transport"],
)
def test_a_failed_login_is_a_refusal_and_nothing_is_sent(gbp, falla) -> None:
    """No create call was made, so nothing was created: safe to report as a refusal."""
    gbp["login"] = falla

    with pytest.raises(GbpAltaRechazada, match="usuario de GBP del vendedor"):
        asyncio.run(crear_cliente_gbp(_alta(), CRED))

    assert gbp["llamadas"] == []
