"""A fake Nubimetrics MCP server for the tests, answering with what the real one answered on 09/12
(tests/fixtures/nubimetrics, captured; the explorer answer trimmed to 8 listings and the fields the app reads). The rate-limit text is the one
documented in the server's resource nubi://nubi_rules/rate_limits."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

import httpx

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "nubimetrics"
KEY = "test-key-never-shown"


def _sse(nombre: str) -> str:
    return (FIXTURES / nombre).read_text()


def _explorador() -> str:
    """The explorer's answer for "hex s" + MIKROTIK, as the server frames it."""
    datos = json.loads((FIXTURES / "explorer_hex_s.json").read_text())
    return _sse_de({"jsonrpc": "2.0", "id": 2, "result": {"content": [], "structuredContent": datos}})


def _sse_de(msg: dict) -> str:
    return "event: message\r\ndata: " + json.dumps(msg) + "\r\n\r\n"


def _limite(id_: int, segundos: int) -> str:
    texto = f"Rate limit exceeded: 60/hour. Retry after {segundos}s."
    return _sse_de(
        {"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": texto}], "isError": True}}
    )


class Servidor:
    """Answers each `tools/call` with the next scripted body; records every request."""

    def __init__(self, *llamadas: str, al_llamar: Optional[Callable[[], None]] = None) -> None:
        self.llamadas = list(llamadas)
        self.pedidos: list[httpx.Request] = []
        self.al_llamar = al_llamar  # runs on each tools/call, e.g. to look at the caller's state meanwhile

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.pedidos.append(request)
        cuerpo = json.loads(request.content)
        sse = {"Content-Type": "text/event-stream"}
        if cuerpo["method"] == "initialize":
            return httpx.Response(200, headers={**sse, "Mcp-Session-Id": "s-1"}, text=_sse("initialize.sse"))
        if cuerpo["method"] == "notifications/initialized":
            return httpx.Response(202)
        if self.al_llamar:
            self.al_llamar()
        return httpx.Response(200, headers=sse, text=self.llamadas.pop(0))

    def metodos(self) -> list[str]:
        return [json.loads(p.content)["method"] for p in self.pedidos]
