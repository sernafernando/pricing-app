"""Client for Nubimetrics' MCP server (handoffs/nubimetrics-plan.md, owner L2: the company's key, used by the server).

Plain JSON-RPC over streamable HTTP: `initialize` (the answer carries `Mcp-Session-Id`), `notifications/initialized`,
then `tools/call`. Answers come framed as SSE (`event: message` / `data: {...}`); every tool returns its result as
structured JSON (`structuredContent`). A tool's refusal is `isError: true` with a text, e.g. "Invalid credentials" or
"Rate limit exceeded: N/hour. Retry after Xs." (nubi://nubi_rules/rate_limits).

Quota care, since the limit is the account's and insisting brings stricter moderation (owner L4: Nubimetrics does not
answer support, so we are conservative): at most one call every `NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS` from this
process, and a rate limit is retried at most twice with exponential backoff, never under the time it asks
for and never more than `ESPERA_MAXIMA` each, so no request hangs on it. One that persists or asks for longer, and a
refused key, raise at once: the caller (`nubimetrics_mercado`) turns the integration off and alerts the admins. The key
never appears in an error.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Dict, Optional

import httpx

from app.core.config import settings

URL = "https://mcp.nubimetrics.com/mcp"
PROTOCOLO = "2025-06-18"
TIMEOUT = httpx.Timeout(120.0, connect=10.0)  # 120 s: the server's own limit for its heaviest call
REINTENTOS = 2
ESPERA_BASE = 1.0  # exponential backoff: 1 s, 2 s, ... never under the time Nubimetrics asks for
ESPERA_MAXIMA = 10.0
CLIENTE = {"name": "gauss-pricing", "version": "1"}  # who we are, honestly
_RETRY_AFTER = re.compile(r"Retry after (\d+(?:\.\d+)?)s", re.IGNORECASE)

# Tests replace these: the HTTP transport (None = the network) and the wait.
TRANSPORTE: Optional[httpx.BaseTransport] = None
_dormir: Callable[[float], None] = time.sleep

_candado = threading.Lock()
_estado = {"ultima": 0.0}


def reiniciar_estado() -> None:
    """Forget the last call (tests)."""
    _estado.update(ultima=0.0)


class NubimetricsError(Exception):
    """Nubimetrics refused or failed; the message is safe to show (it never carries the key)."""


class NubimetricsNoConfigurado(NubimetricsError):
    """No key configured: nothing is sent."""


class NubimetricsLimite(NubimetricsError):
    """The account's rate limit, after the retries (or asking for a longer wait than we keep a request hanging)."""


class NubimetricsCredenciales(NubimetricsError):
    """The key was refused (HTTP 401/403 or "Invalid credentials")."""


class NubimetricsCliente:
    def __init__(self, api_key: Optional[str], transport: Optional[httpx.BaseTransport] = None) -> None:
        self._key = api_key
        self._transport = transport
        self._sesion: Optional[str] = None
        self._id = 0

    def llamar(self, tool: str, argumentos: Dict[str, Any]) -> Dict[str, Any]:
        """Run `tool` with `argumentos` (sent inside `inp`, as every Nubimetrics tool expects) and return its
        structured answer. Raises NubimetricsNoConfigurado, NubimetricsLimite, NubimetricsCredenciales or
        NubimetricsError."""
        if not self._key:
            raise NubimetricsNoConfigurado("Nubimetrics no está configurado")
        with httpx.Client(timeout=TIMEOUT, transport=self._transport) as http:
            for intento in range(REINTENTOS + 1):
                resultado = self._pedir(http, "tools/call", {"name": tool, "arguments": {"inp": argumentos}})
                if not resultado.get("isError"):
                    datos = resultado.get("structuredContent")
                    if not isinstance(datos, dict):
                        raise NubimetricsError(f"Nubimetrics devolvió una respuesta sin datos para {tool}")
                    return datos
                texto = self._texto(resultado)
                if "invalid credentials" in texto.lower():
                    raise NubimetricsCredenciales(f"Nubimetrics rechazó la clave: {texto}")
                espera = _RETRY_AFTER.search(texto)
                if espera is None:
                    raise NubimetricsError(f"Nubimetrics rechazó {tool}: {texto}")
                segundos = max(float(espera.group(1)), ESPERA_BASE * 2**intento)
                if intento == REINTENTOS or segundos > ESPERA_MAXIMA:
                    raise NubimetricsLimite(f"Nubimetrics limitó las consultas: {texto}")
                _dormir(segundos)
        raise NubimetricsError("unreachable")  # pragma: no cover

    def _texto(self, resultado: Dict[str, Any]) -> str:
        partes = [c.get("text", "") for c in resultado.get("content") or [] if isinstance(c, dict)]
        return " ".join(partes).replace(self._key or "\0", "***").strip() or "sin detalle"

    def _pedir(self, http: httpx.Client, metodo: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if self._sesion is None:
            self._sesion = ""  # the initialize request itself goes without one
            self._post(
                http,
                "initialize",
                {
                    "protocolVersion": PROTOCOLO,
                    "capabilities": {},
                    "clientInfo": CLIENTE,
                },
            )
            self._post(http, "notifications/initialized", None)
        return self._post(http, metodo, params)

    def _post(self, http: httpx.Client, metodo: str, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        cuerpo: Dict[str, Any] = {"jsonrpc": "2.0", "method": metodo}
        if params is not None:
            self._id += 1
            cuerpo.update(id=self._id, params=params)
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self._sesion:
            headers["Mcp-Session-Id"] = self._sesion
        self._esperar_turno()
        try:
            r = http.post(URL, json=cuerpo, headers=headers)
        except httpx.HTTPError as e:
            raise NubimetricsError(f"No se pudo conectar con Nubimetrics ({type(e).__name__})") from None
        if r.status_code in (401, 403):
            raise NubimetricsCredenciales(f"Nubimetrics rechazó la clave (HTTP {r.status_code})")
        if r.status_code >= 400:
            raise NubimetricsError(f"Nubimetrics respondió HTTP {r.status_code}")
        if metodo == "initialize":
            self._sesion = r.headers.get("Mcp-Session-Id") or ""
        if "id" not in cuerpo:
            return {}
        mensaje = _mensaje(r)
        if "error" in mensaje:
            raise NubimetricsError(f"Nubimetrics: {mensaje['error'].get('message', 'error')}")
        return mensaje.get("result") or {}

    @staticmethod
    def _esperar_turno() -> None:
        """Take the next turn (one every NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS) and wait for it outside the lock, so
        waiting never blocks the other requests from taking theirs."""
        with _candado:
            ahora = time.monotonic()
            turno = (
                max(ahora, _estado["ultima"] + settings.NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS)
                if _estado["ultima"]
                else ahora
            )
            _estado["ultima"] = turno
        if turno > ahora:
            _dormir(turno - ahora)


def _mensaje(r: httpx.Response) -> Dict[str, Any]:
    """The JSON-RPC message of an answer, plain JSON or the last `data:` of an SSE stream."""
    try:
        if "text/event-stream" in r.headers.get("Content-Type", ""):
            datos = [linea[5:].strip() for linea in r.text.splitlines() if linea.startswith("data:")]
            return json.loads(datos[-1])
        return r.json()
    except (ValueError, IndexError):
        raise NubimetricsError("Nubimetrics devolvió una respuesta ilegible") from None


def cliente() -> NubimetricsCliente:
    """A client with the configured key."""
    return NubimetricsCliente(settings.NUBIMETRICS_API_KEY, transport=TRANSPORTE)
