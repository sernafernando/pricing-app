"""Nubimetrics MCP client (handoffs/nubimetrics-plan.md PR1): JSON-RPC over streamable HTTP, answers framed as SSE.

The fake server (tests/_nubimetrics_servidor.py) answers with what the real one answered on 09/12.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.services import nubimetrics_cliente as nc
from tests._nubimetrics_servidor import KEY, Servidor, _limite, _sse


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
    servidor = Servidor(_sse("explorer_hex_s.sse"))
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


def test_a_rate_limit_is_retried_after_the_time_it_asks_then_the_answer_is_returned(_sin_pausa):
    servidor = Servidor(_limite(2, 5), _sse("explorer_hex_s.sse"))
    assert _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})["total"] == 98
    assert len(_sin_pausa) == 1 and _sin_pausa[0] >= 5


def test_rate_limits_are_retried_with_exponential_backoff_then_raised(_sin_pausa):
    servidor = Servidor(_limite(2, 0), _limite(2, 0), _limite(2, 0))
    with pytest.raises(nc.NubimetricsLimite):
        _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})
    assert _sin_pausa == [1.0, 2.0]  # 3 attempts, the waits doubling
    assert servidor.metodos().count("tools/call") == 3


def test_a_long_rate_limit_wait_is_not_slept_it_is_raised_at_once(_sin_pausa):
    servidor = Servidor(_limite(2, 600))
    with pytest.raises(nc.NubimetricsLimite):
        _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})
    assert _sin_pausa == []
    assert servidor.metodos().count("tools/call") == 1


def test_a_key_refused_with_http_401_or_403_is_a_credentials_error():
    for estado in (401, 403):
        transporte = httpx.MockTransport(lambda request, estado=estado: httpx.Response(estado))
        with pytest.raises(nc.NubimetricsCredenciales):
            nc.NubimetricsCliente(KEY, transport=transporte).llamar("nubi_seller_info", {})


def test_it_introduces_itself_as_gauss_pricing():
    servidor = Servidor(_sse("explorer_hex_s.sse"))
    _cliente(servidor).llamar("meli_publication_explorer", {"title": "hex s"})
    inicio = json.loads(servidor.pedidos[0].content)
    assert inicio["params"]["clientInfo"]["name"] == "gauss-pricing"


def test_calls_from_this_server_are_spaced_out(_sin_pausa, monkeypatch):
    monkeypatch.setattr(nc.settings, "NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS", 2.0)
    servidor = Servidor(_sse("explorer_hex_s.sse"), _sse("explorer_hex_s.sse"))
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
