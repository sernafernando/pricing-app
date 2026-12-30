"""Nubimetrics MCP client (handoffs/nubimetrics-plan.md PR1): JSON-RPC over streamable HTTP, answers framed as SSE.

The fake server (tests/_nubimetrics_servidor.py) answers with what the real one answered on 09/12.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.services import nubimetrics_cliente as nc
from tests._nubimetrics_servidor import KEY, Servidor, _explorador, _limite, _sse, _sse_de


@pytest.fixture(autouse=True)
def _sin_pausa(monkeypatch):
    """Records the waits; no spacing between calls, so only a rate limit's wait is recorded."""
    monkeypatch.setattr(nc.settings, "NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS", 0.0)
    esperas: list[float] = []
    monkeypatch.setattr(nc, "_dormir", esperas.append)
    nc.reiniciar_estado()
    yield esperas
    nc.reiniciar_estado()


def _cliente(servidor: Servidor) -> nc.NubimetricsCliente:
    return nc.NubimetricsCliente(KEY, transport=httpx.MockTransport(servidor))


def test_a_search_is_one_request_and_one_unit_without_greeting_nor_session():
    servidor = Servidor(_explorador())
    reservas: list[int] = []
    cliente = nc.NubimetricsCliente(KEY, httpx.MockTransport(servidor), reservar=lambda: reservas.append(1))
    datos = cliente.llamar("meli_publication_explorer", {"title": "hex s", "brand": "MIKROTIK"})

    assert datos["total"] == 98
    assert datos["data_range"] == {"from_date": "2026-11-01", "to_date": "2026-12-08"}
    assert len(datos["publications"]) == 8
    assert servidor.metodos() == ["tools/call"] and len(reservas) == 1
    llamada = servidor.pedidos[0]
    assert llamada.headers["Authorization"] == f"Bearer {KEY}"
    assert "Mcp-Session-Id" not in llamada.headers
    assert json.loads(llamada.content)["params"] == {
        "name": "meli_publication_explorer",
        "arguments": {"inp": {"title": "hex s", "brand": "MIKROTIK"}},
    }


def test_refused_credentials_are_a_clear_error_that_never_carries_the_key():
    with pytest.raises(nc.NubimetricsError) as error:
        _cliente(Servidor(_sse("invalid_credentials.sse"))).llamar("nubi_seller_info", {})
    assert "Invalid credentials" in str(error.value)
    assert KEY not in str(error.value)
    assert isinstance(error.value, nc.NubimetricsCredenciales)


@pytest.mark.parametrize("segundos", [0, 5, 600])
def test_any_rate_limit_is_raised_at_once_never_retried(_sin_pausa, segundos):
    servidor = Servidor(_limite(2, segundos), _explorador())
    with pytest.raises(nc.NubimetricsLimite):
        _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})
    assert _sin_pausa == []
    assert servidor.metodos() == ["tools/call"]


def test_a_rate_limit_in_a_json_rpc_error_is_a_rate_limit_too():
    error = _sse_de({"jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": "Rate limit exceeded: 30/minute"}})
    cliente = _cliente(Servidor(error))
    with pytest.raises(nc.NubimetricsLimite):
        cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    assert cliente.limite_visto == (30, "minute")


def _caido_y_despues(*estados: int) -> tuple[httpx.MockTransport, list[str]]:
    """Each call answers the next status of `estados` (5xx = down), then the explorer."""
    pendientes = list(estados)
    metodos: list[str] = []

    def responder(request: httpx.Request) -> httpx.Response:
        metodos.append(json.loads(request.content)["method"])
        sse = {"Content-Type": "text/event-stream"}
        if pendientes:
            return httpx.Response(pendientes.pop(0))
        return httpx.Response(200, headers=sse, text=_explorador())

    return httpx.MockTransport(responder), metodos


def test_an_outage_is_retried_with_exponential_backoff(_sin_pausa):
    transporte, metodos = _caido_y_despues(503, 502)
    datos = nc.NubimetricsCliente(KEY, transport=transporte).llamar("meli_publication_explorer", {"title": "hex s"})
    assert datos["total"] == 98
    assert _sin_pausa == [1.0, 2.0]
    assert metodos == ["tools/call"] * 3


def test_an_outage_that_persists_is_an_error_after_two_retries(_sin_pausa):
    transporte, metodos = _caido_y_despues(503, 503, 503)
    with pytest.raises(nc.NubimetricsError, match="HTTP 503"):
        nc.NubimetricsCliente(KEY, transport=transporte).llamar("meli_publication_explorer", {"title": "hex s"})
    assert metodos == ["tools/call"] * 3


def test_a_key_refused_with_http_401_or_403_is_a_credentials_error():
    for estado in (401, 403):
        servidor = Servidor(sin_sesion=httpx.Response(estado, text="Missing session ID"))
        with pytest.raises(nc.NubimetricsCredenciales):
            _cliente(servidor).llamar("nubi_seller_info", {})
        assert servidor.metodos() == ["tools/call"]


SALUDO = ["initialize", "notifications/initialized"]


def _error_rpc(mensaje: str, estado: int = 200) -> httpx.Response:
    """How MCP servers refuse at the protocol level, plain JSON."""
    cuerpo = {"jsonrpc": "2.0", "id": "server-error", "error": {"code": -32600, "message": mensaje}}
    return httpx.Response(estado, json=cuerpo)


@pytest.mark.parametrize(
    "rechazo",
    [
        _error_rpc("Bad Request: Missing session ID", 400),
        _error_rpc("Bad Request: Server not initialized", 400),
        _error_rpc("Session not found", 404),
        httpx.Response(400, text="Mcp-Session-Id header is required"),
        _error_rpc("Bad Request: No valid session ID provided"),
        _error_rpc("Received request before initialization was complete"),
    ],
)
def test_if_it_asks_for_a_session_it_greets_once_and_repeats_the_search_once(rechazo):
    servidor = Servidor(_explorador(), _explorador(), sin_sesion=rechazo)
    reservas: list[int] = []
    cliente = nc.NubimetricsCliente(KEY, httpx.MockTransport(servidor), reservar=lambda: reservas.append(1))
    assert cliente.llamar("meli_publication_explorer", {"title": "hex s"})["total"] == 98
    assert servidor.metodos() == ["tools/call", *SALUDO, "tools/call"]
    assert len(reservas) == 4
    primera, inicio, aviso, segunda = servidor.pedidos
    assert json.loads(inicio.content)["params"]["clientInfo"]["name"] == "gauss-pricing"
    assert "Mcp-Session-Id" not in inicio.headers
    assert aviso.headers["Mcp-Session-Id"] == segunda.headers["Mcp-Session-Id"] == "s-1"
    assert json.loads(primera.content)["params"] == json.loads(segunda.content)["params"]

    # The session is not kept: the next search starts without one again.
    cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    assert "Mcp-Session-Id" not in servidor.pedidos[4].headers


def test_a_search_refused_again_after_the_greeting_is_an_error():
    metodos: list[str] = []

    def responder(request: httpx.Request) -> httpx.Response:
        metodos.append(json.loads(request.content)["method"])
        if metodos[-1] == "initialize":
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=_sse("initialize.sse"))
        return httpx.Response(202) if metodos[-1] in SALUDO else _error_rpc("Session not found", 404)

    with pytest.raises(nc.NubimetricsError, match="HTTP 404"):
        nc.NubimetricsCliente(KEY, transport=httpx.MockTransport(responder)).llamar("x", {})
    assert metodos == ["tools/call", *SALUDO, "tools/call"]


def test_an_outage_after_the_greeting_repeats_the_search_not_the_greeting(_sin_pausa):
    metodos: list[str] = []
    llamadas = [_error_rpc("Missing session ID", 400), httpx.Response(503)]

    def responder(request: httpx.Request) -> httpx.Response:
        metodos.append(json.loads(request.content)["method"])
        sse = {"Content-Type": "text/event-stream"}
        if metodos[-1] == "initialize":
            return httpx.Response(200, headers={**sse, "Mcp-Session-Id": "s-1"}, text=_sse("initialize.sse"))
        if metodos[-1] in SALUDO:
            return httpx.Response(202)
        return llamadas.pop(0) if llamadas else httpx.Response(200, headers=sse, text=_explorador())

    cliente = nc.NubimetricsCliente(KEY, transport=httpx.MockTransport(responder))
    assert cliente.llamar("x", {})["total"] == 98
    assert metodos == ["tools/call", *SALUDO, "tools/call", "tools/call"]
    assert _sin_pausa == [1.0]


@pytest.mark.parametrize(
    ("respuesta", "error"),
    [
        (httpx.Response(429, text="Missing session ID"), nc.NubimetricsLimite),
        (_error_rpc("Rate limit exceeded: 30/minute. Session not found"), nc.NubimetricsLimite),
        (_error_rpc("Session expired. Retry after 60s"), nc.NubimetricsLimite),
        (_error_rpc("Invalid credentials: missing session"), nc.NubimetricsCredenciales),
        (_error_rpc("Rate limit exceeded: 30/minute. Session not found", 400), nc.NubimetricsError),
        (httpx.Response(400, text="Bad Request"), nc.NubimetricsError),
        (httpx.Response(404), nc.NubimetricsError),
        (_error_rpc("boom"), nc.NubimetricsError),
        (_error_rpc("Too many active sessions"), nc.NubimetricsError),
        (httpx.Response(422, text="Missing session ID"), nc.NubimetricsError),
    ],
)
def test_any_other_refusal_is_neither_greeted_nor_repeated(_sin_pausa, respuesta, error):
    servidor = Servidor(_explorador(), sin_sesion=respuesta)
    with pytest.raises(error) as visto:
        _cliente(servidor).llamar("x", {})
    assert type(visto.value) is error
    assert servidor.metodos() == ["tools/call"] and _sin_pausa == []


def test_a_tool_that_talks_about_sessions_is_not_greeted():
    texto = {"content": [{"type": "text", "text": "Session not found"}], "isError": True}
    servidor = Servidor(_sse_de({"jsonrpc": "2.0", "id": 1, "result": texto}), _explorador())
    with pytest.raises(nc.NubimetricsError, match="Session not found"):
        _cliente(servidor).llamar("x", {})
    assert servidor.metodos() == ["tools/call"]


def test_calls_from_this_server_are_spaced_out(_sin_pausa, monkeypatch):
    monkeypatch.setattr(nc.settings, "NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS", 2.0)
    servidor = Servidor(_explorador(), _explorador())
    cliente = _cliente(servidor)
    cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    assert len(_sin_pausa) == 1 and _sin_pausa[0] > 0  # the second waited for its turn


def test_without_a_key_nothing_is_sent():
    servidor = Servidor()
    with pytest.raises(nc.NubimetricsNoConfigurado):
        nc.NubimetricsCliente(None, transport=httpx.MockTransport(servidor)).llamar("nubi_seller_info", {})
    assert servidor.pedidos == []


def _respuesta(cuerpo: str, estado: int = 200) -> httpx.MockTransport:
    """Every request answers `cuerpo` with `estado`."""
    sse = {"Content-Type": "text/event-stream"}
    return httpx.MockTransport(lambda _request: httpx.Response(estado, headers=sse, text=cuerpo))


def test_an_http_429_is_a_rate_limit_raised_at_once(_sin_pausa):
    with pytest.raises(nc.NubimetricsLimite):
        nc.NubimetricsCliente(KEY, transport=_respuesta("", 429)).llamar("nubi_seller_info", {})
    assert _sin_pausa == []


def test_a_rate_limit_text_without_retry_after_is_a_rate_limit_and_its_limit_is_kept():
    texto = "Rate limit exceeded: 120/hour."
    limite = _sse_de(
        {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": texto}], "isError": True}}
    )
    cliente = _cliente(Servidor(limite))
    with pytest.raises(nc.NubimetricsLimite):
        cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    assert cliente.limite_visto == (120, "hour")


def test_every_request_takes_its_unit_of_the_budget_retries_included():
    reservas: list[int] = []
    transporte, metodos = _caido_y_despues(503)
    cliente = nc.NubimetricsCliente(KEY, transport=transporte, reservar=lambda: reservas.append(1))
    cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    assert len(reservas) == len(metodos) == 2  # call, retry


def test_a_body_trickled_past_the_request_time_is_cut(monkeypatch):
    ahora = [0.0]

    def reloj() -> float:
        ahora[0] += 5.0  # every look at the clock, 5 s went by
        return ahora[0]

    monkeypatch.setattr(nc, "_reloj", reloj)
    monkeypatch.setattr(nc, "PLAZO_TOTAL", 1000.0)

    def responder(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=_Goteo())

    with pytest.raises(nc.NubimetricsError, match="tardó demasiado"):
        nc.NubimetricsCliente(KEY, transport=httpx.MockTransport(responder)).llamar("x", {})


class _Goteo(httpx.SyncByteStream):
    """A body sent one byte at a time, forever."""

    def __iter__(self):
        while True:
            yield b"d"


def test_when_the_budget_refuses_nothing_is_sent():
    def sin_cupo() -> None:
        raise nc.NubimetricsError("sin cupo")

    servidor = Servidor(_explorador())
    with pytest.raises(nc.NubimetricsError, match="sin cupo"):
        nc.NubimetricsCliente(KEY, transport=httpx.MockTransport(servidor), reservar=sin_cupo).llamar("x", {})
    assert servidor.pedidos == []


def test_an_answer_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(nc, "TAMANO_MAXIMO", 100)
    with pytest.raises(nc.NubimetricsError, match="demasiado grande"):
        _cliente(Servidor(_explorador())).llamar("meli_publication_explorer", {"title": "hex s"})


@pytest.mark.parametrize(
    "mensaje",
    [
        {"jsonrpc": "2.0", "id": 2, "error": "boom"},
        {"jsonrpc": "2.0", "id": 2, "result": ["not", "an", "object"]},
        ["not", "an", "object"],
    ],
)
def test_malformed_messages_are_a_clear_error_not_a_crash(mensaje):
    with pytest.raises(nc.NubimetricsError) as error:
        nc.NubimetricsCliente(KEY, transport=_respuesta(_sse_de(mensaje))).llamar("x", {})
    assert type(error.value) is nc.NubimetricsError


def test_a_whole_call_has_a_deadline(monkeypatch):
    reloj = iter([0.0, nc.PLAZO_TOTAL + 1] + [nc.PLAZO_TOTAL + 1] * 10)
    monkeypatch.setattr(nc, "_reloj", lambda: next(reloj))
    servidor = Servidor(_explorador())
    with pytest.raises(nc.NubimetricsError, match="tardó demasiado"):
        _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})
    assert servidor.pedidos == []
