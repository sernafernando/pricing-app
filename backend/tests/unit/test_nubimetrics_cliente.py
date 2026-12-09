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


def test_a_tool_call_opens_a_session_and_returns_the_structured_answer():
    servidor = Servidor(_explorador())
    datos = _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s", "brand": "MIKROTIK"})

    assert datos["total"] == 98
    assert datos["data_range"] == {"from_date": "2026-11-01", "to_date": "2026-12-08"}
    assert len(datos["publications"]) == 8
    assert servidor.metodos() == ["initialize", "notifications/initialized", "tools/call"]
    llamada = servidor.pedidos[-1]
    assert llamada.headers["Authorization"] == f"Bearer {KEY}"
    assert llamada.headers["Mcp-Session-Id"] == "s-1"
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
    assert servidor.metodos().count("tools/call") == 1


def test_a_rate_limit_in_a_json_rpc_error_is_a_rate_limit_too():
    error = _sse_de({"jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": "Rate limit exceeded: 30/minute"}})
    cliente = _cliente(Servidor(error))
    with pytest.raises(nc.NubimetricsLimite):
        cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    assert cliente.limite_visto == (30, "minute")


def _caido_y_despues(*estados: int) -> tuple[httpx.MockTransport, list[str]]:
    """Initialize answers; each call answers the next status of `estados` (5xx = down), then the explorer."""
    pendientes = list(estados)
    metodos: list[str] = []

    def responder(request: httpx.Request) -> httpx.Response:
        metodo = json.loads(request.content)["method"]
        metodos.append(metodo)
        sse = {"Content-Type": "text/event-stream"}
        if metodo == "initialize":
            return httpx.Response(200, headers={**sse, "Mcp-Session-Id": "s-1"}, text=_sse("initialize.sse"))
        if metodo == "notifications/initialized":
            return httpx.Response(202)
        if pendientes:
            return httpx.Response(pendientes.pop(0))
        return httpx.Response(200, headers=sse, text=_explorador())

    return httpx.MockTransport(responder), metodos


def test_an_outage_is_retried_with_exponential_backoff(_sin_pausa):
    transporte, metodos = _caido_y_despues(503, 502)
    datos = nc.NubimetricsCliente(KEY, transport=transporte).llamar("meli_publication_explorer", {"title": "hex s"})
    assert datos["total"] == 98
    assert _sin_pausa == [1.0, 2.0]
    assert metodos.count("tools/call") == 3


def test_an_outage_that_persists_is_an_error_after_two_retries(_sin_pausa):
    transporte, metodos = _caido_y_despues(503, 503, 503)
    with pytest.raises(nc.NubimetricsError, match="HTTP 503"):
        nc.NubimetricsCliente(KEY, transport=transporte).llamar("meli_publication_explorer", {"title": "hex s"})
    assert metodos.count("tools/call") == 3


def test_a_key_refused_with_http_401_or_403_is_a_credentials_error():
    for estado in (401, 403):
        transporte = httpx.MockTransport(lambda request, estado=estado: httpx.Response(estado))
        with pytest.raises(nc.NubimetricsCredenciales):
            nc.NubimetricsCliente(KEY, transport=transporte).llamar("nubi_seller_info", {})


def test_it_introduces_itself_as_gauss_pricing():
    servidor = Servidor(_explorador())
    _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})
    inicio = json.loads(servidor.pedidos[0].content)
    assert inicio["params"]["clientInfo"]["name"] == "gauss-pricing"


def test_calls_from_this_server_are_spaced_out(_sin_pausa, monkeypatch):
    monkeypatch.setattr(nc.settings, "NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS", 2.0)
    servidor = Servidor(_explorador(), _explorador())
    cliente = _cliente(servidor)
    cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    cliente.llamar("meli_publication_explorer", {"title": "hex s"})
    # initialize, initialized, call, call: every request after the first waited for its turn.
    assert len(_sin_pausa) == 3 and all(e > 0 for e in _sin_pausa)


def test_without_a_key_nothing_is_sent():
    servidor = Servidor()
    with pytest.raises(nc.NubimetricsNoConfigurado):
        nc.NubimetricsCliente(None, transport=httpx.MockTransport(servidor)).llamar("nubi_seller_info", {})
    assert servidor.pedidos == []


def _respuesta(cuerpo: str, estado: int = 200) -> httpx.MockTransport:
    """Initialize answers normally; the call answers `cuerpo` with `estado`."""

    def responder(request: httpx.Request) -> httpx.Response:
        metodo = json.loads(request.content)["method"]
        if metodo == "initialize":
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=_sse("initialize.sse"))
        if metodo == "notifications/initialized":
            return httpx.Response(202)
        return httpx.Response(estado, headers={"Content-Type": "text/event-stream"}, text=cuerpo)

    return httpx.MockTransport(responder)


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
    assert len(reservas) == len(metodos) == 4  # initialize, notification, call, retry


def test_a_body_trickled_past_the_request_time_is_cut(monkeypatch):
    ahora = [0.0]

    def reloj() -> float:
        ahora[0] += 5.0  # every look at the clock, 5 s went by
        return ahora[0]

    monkeypatch.setattr(nc, "_reloj", reloj)
    monkeypatch.setattr(nc, "PLAZO_TOTAL", 1000.0)

    def responder(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["method"] == "notifications/initialized":
            return httpx.Response(202)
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
