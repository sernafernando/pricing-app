"""The internal service token on the app's own loopback HTTP calls.

Crons, workers and the API itself call `/api/gbp-parser` (and could call the sync endpoints) at
`settings.GBP_PARSER_URL`, http://localhost:8002, with plain httpx clients from about 90 modules. Those endpoints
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


def _token_para(request: httpx.Request) -> str | None:
    from app.core.config import settings

    token = settings.INTERNAL_SERVICE_TOKEN
    origen = _origen_interno()
    if not token or origen is None:
        return None
    url = request.url
    port = url.port or _DEFAULT_PORTS.get(url.scheme, 0)
    if url.scheme != origen[0] or url.host.lower() not in _LOOPBACK_HOSTS or port != origen[2]:
        return None
    return token


def _firmar(request: httpx.Request) -> None:
    if INTERNAL_TOKEN_HEADER in request.headers:
        return
    token = _token_para(request)
    if token:
        request.headers[INTERNAL_TOKEN_HEADER] = token


def instalar() -> None:
    """Wrap httpx's Client.send / AsyncClient.send once per process."""
    global _instalado
    if _instalado:
        return
    _instalado = True

    send = httpx.Client.send
    asend = httpx.AsyncClient.send

    def send_con_token(self: httpx.Client, request: httpx.Request, *args: Any, **kwargs: Any) -> httpx.Response:
        _firmar(request)
        return send(self, request, *args, **kwargs)

    async def asend_con_token(
        self: httpx.AsyncClient, request: httpx.Request, *args: Any, **kwargs: Any
    ) -> httpx.Response:
        _firmar(request)
        return await asend(self, request, *args, **kwargs)

    httpx.Client.send = send_con_token  # type: ignore[method-assign]
    httpx.AsyncClient.send = asend_con_token  # type: ignore[method-assign]
