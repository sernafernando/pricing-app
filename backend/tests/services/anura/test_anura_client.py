"""Anura client (anura-etapa1 S4, S5): read-only, and the offline token is never requested by the app.

Anura disables the API when the client_credentials (offline) token is requested repeatedly, so the only grant the app
ever sends is `refresh_token`, with the offline token from settings; the 300 s access token is reused until it nearly
expires. Errors carry the call and the status, never a token, a number or a name."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from app.services.anura.client import AnuraClient, AnuraError, AnuraRateLimitError, AnuraTokenError, AnuraTokens

REFRESH = "offline-refresh-secret"
SECRET = "client-password-secret"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _sso(requests: list[httpx.Request], *, status: int = 200, token: str = "access-1") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": "invalid_grant", "echo": REFRESH})
        return httpx.Response(200, json={"access_token": f"{token}-{len(requests)}", "expires_in": 300})

    return httpx.MockTransport(handler)


def _tokens(requests: list[httpx.Request], clock: Clock, **kwargs) -> AnuraTokens:
    return AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password=SECRET,
        refresh_token=REFRESH,
        transport=_sso(requests, **kwargs),
        now=clock,
    )


def test_the_access_token_comes_from_the_refresh_grant_never_client_credentials() -> None:
    requests: list[httpx.Request] = []
    token = _tokens(requests, Clock()).access_token()

    assert token == "access-1-1"
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    form = parse_qs(request.content.decode())
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == [REFRESH]
    assert form["client_id"] == ["pricing"]
    assert "client_credentials" not in request.content.decode()
    assert "offline_access" not in request.content.decode()
    assert request.headers["authorization"].startswith("Basic ")


def test_the_access_token_is_reused_until_it_nearly_expires() -> None:
    requests: list[httpx.Request] = []
    clock = Clock()
    tokens = _tokens(requests, clock)

    assert tokens.access_token() == "access-1-1"
    clock.now = NOW + timedelta(seconds=200)
    assert tokens.access_token() == "access-1-1"
    assert len(requests) == 1

    clock.now = NOW + timedelta(seconds=280)
    assert tokens.access_token() == "access-1-2"
    assert len(requests) == 2


def test_a_refused_refresh_raises_a_token_error_without_any_secret() -> None:
    requests: list[httpx.Request] = []
    with pytest.raises(AnuraTokenError) as err:
        _tokens(requests, Clock(), status=401).access_token()

    assert err.value.status == 401
    text = f"{err.value!s} {err.value!r}"
    assert REFRESH not in text and SECRET not in text
    assert err.value.__cause__ is None and err.value.__context__ is None
    assert len(requests) == 1


def _rotating_sso(requests: list[httpx.Request], refresh_tokens: list[str]) -> httpx.MockTransport:
    """Keycloak answering each refresh with the next refresh token of the list."""

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = {"access_token": f"access-{len(requests)}", "expires_in": 300}
        body["refresh_token"] = refresh_tokens[len(requests) - 1]
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


def test_a_rotated_refresh_token_is_reported_once_and_used_next_time() -> None:
    requests: list[httpx.Request] = []
    rotated: list[str] = []
    clock = Clock()
    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password=SECRET,
        refresh_token=REFRESH,
        transport=_rotating_sso(requests, ["rotated-1", "rotated-1", "rotated-2"]),
        now=clock,
        on_rotate=rotated.append,
    )

    for _ in range(3):
        tokens.access_token()
        clock.now += timedelta(seconds=300)

    sent = [parse_qs(r.content.decode())["refresh_token"] for r in requests]
    assert sent == [[REFRESH], ["rotated-1"], ["rotated-1"]]
    # Reported only when it changes: the same token again is not a rotation.
    assert rotated == ["rotated-1", "rotated-2"]


def test_a_refresh_answer_without_a_refresh_token_keeps_the_current_one() -> None:
    requests: list[httpx.Request] = []
    rotated: list[str] = []
    clock = Clock()
    tokens = _tokens(requests, clock)
    tokens._on_rotate = rotated.append

    tokens.access_token()
    clock.now += timedelta(seconds=300)
    tokens.access_token()

    assert [parse_qs(r.content.decode())["refresh_token"] for r in requests] == [[REFRESH], [REFRESH]]
    assert rotated == []


def test_a_malformed_expires_in_is_an_anura_error_without_the_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"access_token": "access-x", "expires_in": "soon", "echo": REFRESH})

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password=SECRET,
        refresh_token=REFRESH,
        transport=httpx.MockTransport(handler),
        now=Clock(),
    )

    with pytest.raises(AnuraError) as raised:
        tokens.access_token()

    assert str(raised.value) == "Anura token: InvalidJSON"
    assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_a_rate_limited_refresh_is_transient_and_keeps_the_refresh_token() -> None:
    # A 429 is Anura asking to slow down, not refusing the token: it must not stop the polling until a restart.
    answers = [httpx.Response(429, json={"error": "too_many_requests"}), None]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return answers.pop(0) or httpx.Response(200, json={"access_token": "access-ok", "expires_in": 300})

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password=SECRET,
        refresh_token=REFRESH,
        transport=httpx.MockTransport(handler),
        now=Clock(),
    )

    with pytest.raises(AnuraRateLimitError) as raised:
        tokens.access_token()

    assert not isinstance(raised.value, AnuraTokenError)
    assert str(raised.value) == "Anura token: HTTP 429"
    assert tokens.access_token() == "access-ok"
    assert [parse_qs(r.content.decode())["refresh_token"] for r in requests] == [[REFRESH], [REFRESH]]


def test_a_network_error_on_refresh_is_transient_not_a_refused_token() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password=SECRET,
        refresh_token=REFRESH,
        transport=httpx.MockTransport(boom),
        now=Clock(),
    )
    with pytest.raises(AnuraError) as err:
        tokens.access_token()
    assert not isinstance(err.value, AnuraTokenError)
    assert str(err.value) == "Anura token: ConnectError"


class FakeTokens:
    def __init__(self) -> None:
        self.dropped = 0

    def access_token(self) -> str:
        return "access-x"

    def invalidate(self) -> None:
        self.dropped += 1


def _api(requests: list[httpx.Request], response: httpx.Response) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return httpx.MockTransport(handler)


def test_cdrs_waits_at_most_the_given_timeout() -> None:
    # gbs note 4 on #2457: the handler's budget bounds every wait on Anura, below the client's 60 s default.
    requests: list[httpx.Request] = []
    client = AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=_api(requests, httpx.Response(204)))

    client.cdrs(datetime(2026, 12, 2), datetime(2026, 12, 3), timeout=7.5)
    client.cdrs(datetime(2026, 12, 2), datetime(2026, 12, 3))

    limitado, normal = (r.extensions["timeout"] for r in requests)
    assert set(limitado.values()) == {7.5}
    assert set(normal.values()) == {60.0}


def test_cdrs_is_one_get_with_the_window_and_the_bearer_token() -> None:
    requests: list[httpx.Request] = []
    rows = [{"id": 1, "direction": "IN"}]
    client = AnuraClient(
        "https://api.test/GCAPI/rest", FakeTokens(), transport=_api(requests, httpx.Response(200, json=rows))
    )

    got = client.cdrs(datetime(2026, 12, 2, 0, 0), datetime(2026, 12, 2, 23, 59))

    assert got == rows
    (request,) = requests
    assert request.method == "GET"
    assert request.url.path == "/GCAPI/rest/tenants/stats/cdrs/"
    assert request.url.params["startDate"] == "2026-12-02 00:00"
    assert request.url.params["endDate"] == "2026-12-02 23:59"
    assert request.headers["authorization"] == "Bearer access-x"


def test_an_empty_answer_is_no_calls() -> None:
    client = AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], httpx.Response(204)))
    assert client.cdrs(datetime(2026, 12, 2), datetime(2026, 12, 3)) == []


def test_an_unauthorized_answer_drops_the_cached_token_and_reports_the_status_only() -> None:
    tokens = FakeTokens()
    client = AnuraClient(
        "https://api.test/GCAPI/rest", tokens, transport=_api([], httpx.Response(401, json={"echo": "1123456789"}))
    )
    with pytest.raises(AnuraError) as err:
        client.cdrs(datetime(2026, 12, 2), datetime(2026, 12, 3))
    assert str(err.value) == "Anura cdrs: HTTP 401"
    assert tokens.dropped == 1


# --- accounts and a call's extra info (who answered a call routed through a group) ------------------------------


def test_cuentas_maps_each_account_name_to_its_id() -> None:
    requests: list[httpx.Request] = []
    rows = [{"id": 501, "name": "GRUPO A"}, {"id": 502, "name": "Agente1"}, {"id": 503, "name": "Agente2"}]
    client = AnuraClient(
        "https://api.test/GCAPI/rest", FakeTokens(), transport=_api(requests, httpx.Response(200, json=rows))
    )

    assert client.cuentas(timeout=4.0) == {"GRUPO A": 501, "Agente1": 502, "Agente2": 503}
    (request,) = requests
    assert request.method == "GET"
    assert request.url.path == "/GCAPI/rest/tenants/config/accounts"
    assert request.headers["authorization"] == "Bearer access-x"
    assert set(request.extensions["timeout"].values()) == {4.0}


def test_cuentas_leaves_out_a_name_two_accounts_share() -> None:
    rows = [{"id": 501, "name": "Agente1"}, {"id": 502, "name": "Agente1"}, {"id": 503, "name": "Agente2"}]
    client = AnuraClient(
        "https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], httpx.Response(200, json=rows))
    )

    assert client.cuentas() == {"Agente2": 503}


def test_cuentas_with_no_accounts_is_empty() -> None:
    client = AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], httpx.Response(204)))
    assert client.cuentas() == {}


def test_extra_info_is_the_extra_info_object_of_the_call() -> None:
    requests: list[httpx.Request] = []
    body = {
        "action": "MULTIDIAL",
        "cdrId": 9001,
        "extraInfo": {
            "CDRX_ACCOUNT_NAME": "GRUPO A",
            "CDRX_DIAL_TERMINAL_NAME": "100",
            "CDRX_DIAL_ACCOUNT_NAME": "Agente1",
        },
    }
    client = AnuraClient(
        "https://api.test/GCAPI/rest", FakeTokens(), transport=_api(requests, httpx.Response(200, json=body))
    )

    assert client.extra_info(9001, timeout=4.0) == {
        "CDRX_ACCOUNT_NAME": "GRUPO A",
        "CDRX_DIAL_TERMINAL_NAME": "100",
        "CDRX_DIAL_ACCOUNT_NAME": "Agente1",
    }
    (request,) = requests
    assert request.url.path == "/GCAPI/rest/tenants/stats/cdrs/9001/extra-info"
    assert set(request.extensions["timeout"].values()) == {4.0}


@pytest.mark.parametrize("response", [httpx.Response(204), httpx.Response(200, json={"action": "HANGUP"})])
def test_extra_info_without_an_extra_info_object_is_empty(response: httpx.Response) -> None:
    client = AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], response))
    assert client.extra_info(9001) == {}


@pytest.mark.parametrize("call", ["cuentas", "extra_info"])
def test_a_failed_accounts_or_extra_info_call_reports_the_status_only(call: str) -> None:
    client = AnuraClient(
        "https://api.test/GCAPI/rest",
        FakeTokens(),
        transport=_api([], httpx.Response(500, json={"echo": "Agente1 1123456789"})),
    )
    with pytest.raises(AnuraError) as err:
        client.cuentas() if call == "cuentas" else client.extra_info(9001)

    assert err.value.status == 500
    assert "Agente1" not in str(err.value) and "1123456789" not in str(err.value)
    assert err.value.__cause__ is None


@pytest.mark.parametrize("call", ["cuentas", "extra_info"])
def test_an_unauthorized_accounts_or_extra_info_call_drops_the_cached_token(call: str) -> None:
    tokens = FakeTokens()
    client = AnuraClient("https://api.test/GCAPI/rest", tokens, transport=_api([], httpx.Response(403)))
    with pytest.raises(AnuraError):
        client.cuentas() if call == "cuentas" else client.extra_info(9001)
    assert tokens.dropped == 1


def test_a_network_error_on_extra_info_is_an_anura_error_with_its_type() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=httpx.MockTransport(boom))
    with pytest.raises(AnuraError) as err:
        client.extra_info(9001)
    assert str(err.value) == "Anura extra-info: ConnectError"


# --- the accounts with their extensions (internos' labels, owner 14/12) -----------------------------------------

_ACCOUNTS_INFO = Path(__file__).resolve().parents[2] / "fixtures" / "anura" / "accounts_info.json"


def test_cuentas_info_reads_each_account_with_its_extension_and_type() -> None:
    requests: list[httpx.Request] = []
    body = _ACCOUNTS_INFO.read_bytes()
    client = AnuraClient(
        "https://api.test/GCAPI/rest",
        FakeTokens(),
        transport=_api(requests, httpx.Response(200, content=body, headers={"content-type": "application/json"})),
    )

    got = client.cuentas_info(timeout=4.0)

    assert got == [
        {"id": 9400, "nombre": "Recepcion", "extension": "400", "tipo": "Usuario"},
        {"id": 9101, "nombre": "Ventas2", "extension": "101", "tipo": "Usuario"},
        {"id": 9502, "nombre": "Persona Inventada", "extension": "502", "tipo": "Usuario"},
        {"id": 9102, "nombre": "VENTAS", "extension": "102", "tipo": "Grupo"},
        {"id": 9103, "nombre": "PREATENDEDOR PRINICIPAL", "extension": "103", "tipo": "Preatendedor"},
        # "334 ; *869": the all-digits extension, never the feature code
        {"id": 9334, "nombre": "Mi Correo de Voz", "extension": "334", "tipo": "Voicemail"},
    ]
    (request,) = requests
    assert request.method == "GET"
    assert request.url.path == "/GCAPI/rest/tenants/config/accounts/info"
    assert request.headers["authorization"] == "Bearer access-x"
    assert set(request.extensions["timeout"].values()) == {4.0}


def test_cuentas_info_skips_malformed_accounts_and_takes_the_first_extension_when_none_is_digits() -> None:
    rows = [
        {"account": {"id": "x", "name": "Sin id"}},
        "no es un objeto",
        {"account": {"id": 7, "name": "  Caja  "}, "type": None, "extensionList": ["*9", "*10"]},
        {"account": {"id": 8, "name": ""}, "extensionList": []},
    ]
    client = AnuraClient(
        "https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], httpx.Response(200, json=rows))
    )

    assert client.cuentas_info() == [
        {"id": 7, "nombre": "Caja", "extension": "*9", "tipo": None},
        {"id": 8, "nombre": None, "extension": None, "tipo": None},
    ]


def test_cuentas_info_with_no_accounts_is_empty_and_a_failure_reports_the_status_only() -> None:
    assert (
        AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], httpx.Response(204))).cuentas_info()
        == []
    )
    client = AnuraClient(
        "https://api.test/GCAPI/rest", FakeTokens(), transport=_api([], httpx.Response(429, json={"echo": "Agente1"}))
    )
    with pytest.raises(AnuraError) as err:
        client.cuentas_info()
    assert err.value.status == 429 and "Agente1" not in str(err.value)
