"""The internal service token on the app's own loopback HTTP calls.

Crons, workers and the API itself call `/api/gbp-parser` (and could call the sync endpoints) at
`settings.GBP_PARSER_URL`, http://localhost:8002, with plain httpx or requests clients from about 110 modules. Those endpoints
accept an anonymous caller only with `X-Internal-Token` (`app.api.deps.es_servicio_interno`), so this hook adds it to
exactly those requests: the scheme, loopback host and port of `GBP_PARSER_URL`, nothing else, and only when
`INTERNAL_SERVICE_TOKEN` is configured. Installed once by `app/__init__.py`, which every caller imports.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx

INTERNAL_TOKEN_HEADER = "X-Internal-Token"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_DEFAULT_PORTS = {"http": 80, "https": 443}

_instalado = False


def _origen_interno() -> tuple[str, str, int] | None:
    from app.core.config import settings

    parts = urlsplit(settings.GBP_PARSER_URL)
    host = (parts.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        return None
    return parts.scheme, host, parts.port or _DEFAULT_PORTS.get(parts.scheme, 0)


def _token_para(url: str) -> str | None:
    from app.core.config import settings

    token = settings.INTERNAL_SERVICE_TOKEN
    origen = _origen_interno()
    if not token or origen is None:
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    port = parts.port or _DEFAULT_PORTS.get(parts.scheme, 0)
    if parts.scheme != origen[0] or host not in _LOOPBACK_HOSTS or port != origen[2]:
        return None
    return token


def _firmar(url: str, headers: Any) -> None:
    """Adds the token to `headers` (httpx or requests, both case-insensitive) when `url` is the app's loopback."""
    if INTERNAL_TOKEN_HEADER in headers:
        return
    token = _token_para(url)
    if token:
        headers[INTERNAL_TOKEN_HEADER] = token


def instalar() -> None:
    """Wrap httpx's Client.send / AsyncClient.send and requests' Session.send once per process."""
    global _instalado
    if _instalado:
        return
    _instalado = True

    send = httpx.Client.send
    asend = httpx.AsyncClient.send

    def send_con_token(self: httpx.Client, request: httpx.Request, *args: Any, **kwargs: Any) -> httpx.Response:
        _firmar(str(request.url), request.headers)
        return send(self, request, *args, **kwargs)

    async def asend_con_token(
        self: httpx.AsyncClient, request: httpx.Request, *args: Any, **kwargs: Any
    ) -> httpx.Response:
        _firmar(str(request.url), request.headers)
        return await asend(self, request, *args, **kwargs)

    httpx.Client.send = send_con_token  # type: ignore[method-assign]
    httpx.AsyncClient.send = asend_con_token  # type: ignore[method-assign]

    # requests.get / requests.post go through Session.send too.
    import requests

    rsend = requests.Session.send

    def rsend_con_token(self: requests.Session, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
        _firmar(request.url or "", request.headers)
        return rsend(self, request, **kwargs)

    requests.Session.send = rsend_con_token  # type: ignore[method-assign]
