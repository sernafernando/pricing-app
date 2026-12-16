"""GBP login and SOAP calls with a seller's own web-service user (gbp-ws-vendedores S2, S6, S7).

Without a credential, nothing changes: the general `GBP_USERNAME` user and its shared token, as every read uses.
With one, the SOAP header carries THAT user, escaped as XML text, and its token is kept apart from the general one and
from every other seller's, so a token never travels with another user. No real GBP call: the HTTP client is replaced.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.api.endpoints import gbp_parser
from app.services.gbp.credencial import CredencialGbp

VENDEDORA = CredencialGbp(usuario="ws.v7", password="p&<7>")
VENDEDOR = CredencialGbp(usuario="ws.v8", password="p8")
# VENDEDORA's invented value as it must travel inside the SOAP XML.
ESCAPADA = "p&amp;&lt;7&gt;"


@pytest.fixture()
def http(monkeypatch):
    """A fake HTTP client: records each SOAP envelope and answers from `respuestas` (one per call)."""
    estado = {"enviados": [], "respuestas": []}

    class _Respuesta:
        def __init__(self, texto: str) -> None:
            self.text = texto

    class _Cliente:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self) -> "_Cliente":
            return self

        async def __aexit__(self, *exc) -> None:
            return None

        async def post(self, url, content, headers):
            estado["enviados"].append(content)
            return _Respuesta(estado["respuestas"].pop(0))

    monkeypatch.setattr(gbp_parser.httpx, "AsyncClient", _Cliente)
    monkeypatch.setattr(gbp_parser, "P_USERNAME", "general")
    monkeypatch.setattr(gbp_parser, "P_PASSWORD", "clave-general")
    monkeypatch.setitem(gbp_parser._token_cache, "token", None)
    monkeypatch.setattr(gbp_parser, "_tokens_ws", {})
    return estado


def _token(valor: str) -> str:
    return f"<AuthenticateUserResult>{valor}</AuthenticateUserResult>"


def test_without_a_credential_the_general_user_and_shared_token_are_used(http) -> None:
    http["respuestas"] = [_token("tok-general"), "<ok/>"]

    token = asyncio.run(gbp_parser.authenticate_user())
    asyncio.run(gbp_parser.call_soap_service("<x/>", "accion", token))

    assert token == "tok-general" and gbp_parser._token_cache["token"] == "tok-general"
    assert all("<pUsername>general</pUsername>" in e for e in http["enviados"])
    assert "<pPassword>clave-general</pPassword>" in http["enviados"][1]


def test_a_sellers_credential_goes_in_the_header_escaped(http) -> None:
    http["respuestas"] = [_token("tok-v7"), "<ok/>"]

    token = asyncio.run(gbp_parser.authenticate_user(VENDEDORA))
    asyncio.run(gbp_parser.call_soap_service("<x/>", "accion", token, credencial=VENDEDORA))

    for enviado in http["enviados"]:
        assert "<pUsername>ws.v7</pUsername>" in enviado
        assert "<pPassword>" + ESCAPADA + "</pPassword>" in enviado
        assert "general" not in enviado
    assert "<pAuthenticatedToken>tok-v7</pAuthenticatedToken>" in http["enviados"][1]


def test_each_credential_keeps_its_own_token(http) -> None:
    http["respuestas"] = [_token("tok-v7"), _token("tok-v8")]

    asyncio.run(gbp_parser.authenticate_user(VENDEDORA))
    asyncio.run(gbp_parser.authenticate_user(VENDEDOR))

    assert gbp_parser.token_de(VENDEDORA) == "tok-v7"
    assert gbp_parser.token_de(VENDEDOR) == "tok-v8"
    assert gbp_parser._token_cache["token"] is None
    # Same user, another (invented) value: another token.
    assert gbp_parser.token_de(CredencialGbp(VENDEDORA.usuario, VENDEDORA.password + "-otra")) is None


@pytest.mark.parametrize("respuesta", ["<soap:Fault>no</soap:Fault>", _token(""), _token("-1")])
def test_a_refused_login_raises_and_caches_nothing(http, respuesta) -> None:
    http["respuestas"] = [respuesta]

    with pytest.raises(gbp_parser.GbpLoginFallido) as error:
        asyncio.run(gbp_parser.authenticate_user(VENDEDORA))

    assert isinstance(error.value, HTTPException)
    assert "p&<7>" not in str(error.value.detail)
    assert gbp_parser.token_de(VENDEDORA) is None


def test_the_credential_never_shows_its_password() -> None:
    assert "p&<7>" not in repr(VENDEDORA) and "p&<7>" not in str(VENDEDORA)
