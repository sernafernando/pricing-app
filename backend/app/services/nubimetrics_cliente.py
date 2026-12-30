"""Client for Nubimetrics' MCP server (handoffs/nubimetrics-plan.md, owner L2: the company's key, used by the server).

Plain JSON-RPC over streamable HTTP. A search is one request, `tools/call`, with no greeting nor session: Nubimetrics
answers it (measured 30/12, handoffs/nubimetrics-sesion-tarea.md). Only if it refuses for lack of a session (HTTP
400/404 or a JSON-RPC error that says so) does it greet once, `initialize` (the answer carries `Mcp-Session-Id`) and
`notifications/initialized`, and repeat the search once. The session is not kept for the next search.

Answers come framed as SSE (`event: message` / `data: {...}`); every tool returns its result as structured JSON
(`structuredContent`). A tool's refusal is `isError: true` with a text, e.g. "Invalid credentials" or "Rate limit
exceeded: N/hour. Retry after Xs." (nubi://nubi_rules/rate_limits).

Quota care, since the limit is the account's and insisting brings stricter moderation (owner L4: Nubimetrics does not
answer support, so we are conservative):
- every request sent (each call, each retry and the greeting if there is one) first takes one unit of the budget
  through `reservar`, which refuses when it is used up or the integration is off;
- at most one request every `NUBIMETRICS_SEGUNDOS_ENTRE_LLAMADAS` from this process;
- any rate limit (HTTP 429, a "Rate limit exceeded" or "Retry after" text, in a tool's refusal or a JSON-RPC error)
  is never retried and raises NubimetricsLimite, and a refused key (HTTP 401/403, "Invalid credentials")
  NubimetricsCredenciales: the caller (`nubimetrics_mercado`) turns the integration off and alerts the admins. The
  "N/hour" (or "/minute") a refusal states is kept in `limite_visto`, so the caller can lower the hourly cap;
- Nubimetrics down or unreachable (HTTP 5xx, connection error, timeout) is retried at most twice with exponential
  backoff (1 s, 2 s) within the deadline;
- each request waits `TIMEOUT_PEDIDO` at most (wall clock, body included) and a whole call `PLAZO_TOTAL`; an answer over `TAMANO_MAXIMO` bytes
  is refused.
The key never appears in an error.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings

URL = "https://mcp.nubimetrics.com/mcp"
PROTOCOLO = "2025-06-18"
CLIENTE = {"name": "gauss-pricing", "version": "1"}  # who we are, honestly
TIMEOUT_PEDIDO = 20.0
TIMEOUT_CONEXION = 10.0
PLAZO_TOTAL = 60.0  # one logical call, retries and waits included
TAMANO_MAXIMO = 2_000_000
REINTENTOS = 2
ESPERA_BASE = 1.0  # exponential backoff: 1 s, 2 s
_LIMITE = re.compile(r"rate limit exceeded(?::\s*(\d+)\s*/\s*(hour|minute))?", re.IGNORECASE)
_RETRY_AFTER = re.compile(r"Retry after (\d+(?:\.\d+)?)s", re.IGNORECASE)
# How MCP servers say a session is missing: "Missing session ID", "Session not found", "Server not initialized"...
_FALTA = r"(?:missing|required|no valid|invalid|unknown|expired|terminated|not found)"
_SIN_SESION = re.compile(
    rf"\b{_FALTA}\b.{{0,40}}\bsession\b|\bsession\b.{{0,40}}\b{_FALTA}\b|\bnot initialized\b|\bbefore initialization\b",
    re.IGNORECASE,
)

# Tests replace these: the HTTP transport (None = the network), the wait and the clock.
TRANSPORTE: Optional[httpx.BaseTransport] = None
_dormir: Callable[[float], None] = time.sleep
_reloj: Callable[[], float] = time.monotonic

_candado = threading.Lock()
_estado = {"ultima": 0.0}


def reiniciar_estado() -> None:
    """Forget the last request (tests)."""
    _estado.update(ultima=0.0)


class NubimetricsError(Exception):
    """Nubimetrics refused or failed; the message is safe to show (it never carries the key)."""


class NubimetricsNoConfigurado(NubimetricsError):
    """No key configured: nothing is sent."""


class NubimetricsLimite(NubimetricsError):
    """The account's rate limit: HTTP 429, or a "Rate limit exceeded" that persists or asks for a long wait."""


class NubimetricsCredenciales(NubimetricsError):
    """The key was refused (HTTP 401/403 or "Invalid credentials")."""


class _Pasajero(NubimetricsError):
    """Nubimetrics down or unreachable (HTTP 5xx, connection error, timeout): retried with backoff."""


class _FaltaSesion(NubimetricsError):
    """Nubimetrics asks for a session: the search greets once and is repeated once."""


class NubimetricsCliente:
    def __init__(
        self,
        api_key: Optional[str],
        transport: Optional[httpx.BaseTransport] = None,
        reservar: Optional[Callable[[], None]] = None,
    ) -> None:
        self._key = api_key
        self._transport = transport
        self._reservar = reservar
        self._pide_sesion = False  # for the search being made
        self._sesion: Optional[str] = None
        self._id = 0
        self._plazo = 0.0
        self.limite_visto: Optional[Tuple[int, str]] = None  # (N, "hour" | "minute") from a refusal's text

    def llamar(self, tool: str, argumentos: Dict[str, Any]) -> Dict[str, Any]:
        """Run `tool` with `argumentos` (sent inside `inp`, as every Nubimetrics tool expects) and return its
        structured answer. Raises NubimetricsNoConfigurado, NubimetricsLimite, NubimetricsCredenciales,
        NubimetricsError, or what `reservar` raises."""
        if not self._key:
            raise NubimetricsNoConfigurado("Nubimetrics no está configurado")
        self._plazo = _reloj() + PLAZO_TOTAL
        self._pide_sesion, self._sesion = False, None
        with httpx.Client(transport=self._transport) as http:
            for intento in range(REINTENTOS + 1):
                try:
                    resultado = self._pedir(http, "tools/call", {"name": tool, "arguments": {"inp": argumentos}})
                except _Pasajero:
                    # Nubimetrics down or unreachable (5xx, connection): exponential backoff within the deadline.
                    segundos = ESPERA_BASE * 2**intento
                    if intento == REINTENTOS or _reloj() + segundos >= self._plazo:
                        raise
                    _dormir(segundos)
                    continue
                if not resultado.get("isError"):
                    datos = resultado.get("structuredContent")
                    if not isinstance(datos, dict):
                        raise NubimetricsError(f"Nubimetrics devolvió una respuesta sin datos para {tool}")
                    return datos
                raise self._rechazo(self._texto(resultado), f"Nubimetrics rechazó {tool}")
        raise NubimetricsError("unreachable")  # pragma: no cover

    def _rechazo(self, texto: str, prefijo: str) -> NubimetricsError:
        """A refusal's error: a refused key, a rate limit (any "Rate limit exceeded" or "Retry after", never retried:
        the caller stops the integration), or another refusal. A stated "N/hour" is kept in `limite_visto`."""
        if "invalid credentials" in texto.lower():
            return NubimetricsCredenciales(f"Nubimetrics rechazó la clave: {texto}")
        limite = _LIMITE.search(texto)
        if limite is not None and limite.group(1):
            self.limite_visto = (int(limite.group(1)), limite.group(2).lower())
        if limite is not None or _RETRY_AFTER.search(texto):
            return NubimetricsLimite(f"Nubimetrics limitó las consultas: {texto}")
        return NubimetricsError(f"{prefijo}: {texto}")

    def _texto(self, resultado: Dict[str, Any]) -> str:
        contenido = resultado.get("content")
        partes: List[str] = []
        if isinstance(contenido, list):
            partes = [str(c.get("text", "")) for c in contenido if isinstance(c, dict)]
        return " ".join(partes).replace(self._key or "\0", "***").strip()[:500] or "sin detalle"

    def _pedir(self, http: httpx.Client, metodo: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if not self._pide_sesion:
            try:
                return self._post(http, metodo, params)
            except _FaltaSesion:
                self._pide_sesion = True
        if self._sesion is None:
            self._sesion = ""  # the initialize request itself goes without one
            inicio = {"protocolVersion": PROTOCOLO, "capabilities": {}, "clientInfo": CLIENTE}
            try:
                self._post(http, "initialize", inicio)
                self._post(http, "notifications/initialized", None)
            except NubimetricsError:
                self._sesion = None  # a retry greets again
                raise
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
        if self._reservar is not None:
            self._reservar()
        self._esperar_turno()
        restante = self._plazo - _reloj()
        if restante <= 0:
            raise NubimetricsError("Nubimetrics tardó demasiado en contestar")
        timeout = httpx.Timeout(min(TIMEOUT_PEDIDO, restante), connect=min(TIMEOUT_CONEXION, restante))
        hasta = _reloj() + min(TIMEOUT_PEDIDO, restante)  # wall clock for the whole request, body included
        try:
            with http.stream("POST", URL, json=cuerpo, headers=headers, timeout=timeout) as r:
                if r.status_code in (401, 403):
                    raise NubimetricsCredenciales(f"Nubimetrics rechazó la clave (HTTP {r.status_code})")
                if r.status_code == 429:
                    raise NubimetricsLimite("Nubimetrics limitó las consultas (HTTP 429)")
                if r.status_code >= 500:
                    raise _Pasajero(f"Nubimetrics respondió HTTP {r.status_code}")
                if r.status_code >= 400:
                    falta = r.status_code in (400, 404) and _pide_sesion(_texto_del_rechazo(r, hasta))
                    raise (_FaltaSesion if falta else NubimetricsError)(f"Nubimetrics respondió HTTP {r.status_code}")
                if metodo == "initialize":
                    self._sesion = r.headers.get("Mcp-Session-Id") or ""
                if "id" not in cuerpo:
                    return {}
                tipo = r.headers.get("Content-Type", "")
                crudo = _leer(r, hasta)
        except httpx.HTTPError as e:
            raise _Pasajero(f"No se pudo conectar con Nubimetrics ({type(e).__name__})") from None
        mensaje = _mensaje(crudo, tipo)
        error = mensaje.get("error")
        if error is not None:
            detalle = error.get("message") if isinstance(error, dict) else error
            rechazo = self._rechazo(str(detalle).replace(self._key, "***")[:300], "Nubimetrics")
            raise _FaltaSesion(str(rechazo)) if _pide_sesion(str(detalle)) else rechazo
        resultado = mensaje.get("result")
        if not isinstance(resultado, dict):
            raise NubimetricsError("Nubimetrics devolvió una respuesta ilegible")
        return resultado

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


def _pide_sesion(texto: str) -> bool:
    """Whether a refusal is for lack of a session, and not (also) a rate limit or a refused key."""
    if _LIMITE.search(texto) or _RETRY_AFTER.search(texto) or "invalid credentials" in texto.lower():
        return False
    return _SIN_SESION.search(texto) is not None


def _texto_del_rechazo(r: httpx.Response, hasta: float) -> str:
    """What an HTTP refusal says; nothing if it can't be read: the refusal is the answer."""
    try:
        return _leer(r, hasta).decode("utf-8", "replace")
    except (NubimetricsError, httpx.HTTPError):
        return ""


def _leer(r: httpx.Response, hasta: float) -> bytes:
    """The body, refused past TAMANO_MAXIMO bytes or past `hasta` (a server trickling bytes never resets it)."""
    partes: List[bytes] = []
    total = 0
    for parte in r.iter_bytes():
        if _reloj() > hasta:
            raise NubimetricsError("Nubimetrics tardó demasiado en contestar")
        total += len(parte)
        if total > TAMANO_MAXIMO:
            raise NubimetricsError("Nubimetrics devolvió una respuesta demasiado grande")
        partes.append(parte)
    return b"".join(partes)


def _mensaje(crudo: bytes, tipo: str) -> Dict[str, Any]:
    """The JSON-RPC message of an answer, plain JSON or the last `data:` of an SSE stream; it must be an object."""
    try:
        texto = crudo.decode("utf-8")
        if "text/event-stream" in tipo:
            datos = [linea[5:].strip() for linea in texto.splitlines() if linea.startswith("data:")]
            mensaje = json.loads(datos[-1])
        else:
            mensaje = json.loads(texto)
    except (ValueError, IndexError):
        raise NubimetricsError("Nubimetrics devolvió una respuesta ilegible") from None
    if not isinstance(mensaje, dict):
        raise NubimetricsError("Nubimetrics devolvió una respuesta ilegible")
    return mensaje


def cliente(reservar: Optional[Callable[[], None]] = None) -> NubimetricsCliente:
    """A client with the configured key; `reservar` takes one unit of the budget before each request."""
    return NubimetricsCliente(settings.NUBIMETRICS_API_KEY, transport=TRANSPORTE, reservar=reservar)
