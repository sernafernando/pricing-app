"""The internal service token on the app's own loopback calls (crons, workers, API -> /api/gbp-parser).

Every internal caller (about 110 modules) posts to `settings.GBP_PARSER_URL` (http://localhost:8002/...) with a plain
httpx or requests client. `app.core.internal_auth` adds `X-Internal-Token` to exactly those requests: the app's loopback host and
port, never anywhere else, and only when the token is configured.
"""

import anyio
import httpx
import pytest
from httpx import ASGITransport

import app  # noqa: F401  (installs the hook, as every caller's `from app...` does)
from app.core import internal_auth
from app.core.config import settings

SECRET = "test-internal-token-0123456789abcdef"


@pytest.fixture()
def secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", SECRET)
    monkeypatch.setattr(settings, "GBP_PARSER_URL", "http://localhost:8002/api/gbp-parser")
    return SECRET


def _sent_headers(url: str) -> httpx.Headers:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        client.post(url, json={})
    return seen[0].headers


async def _sent_headers_async(url: str) -> httpx.Headers:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await client.post(url, json={})
    return seen[0].headers


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8002/api/gbp-parser",
        "http://127.0.0.1:8002/api/gbp-parser",
        "http://[::1]:8002/api/gbp-parser",
        "http://localhost:8002/api/sync-tipo-cambio",
    ],
)
def test_loopback_calls_to_the_app_carry_the_token(secret: str, url: str):
    assert _sent_headers(url)[internal_auth.INTERNAL_TOKEN_HEADER] == SECRET


def test_async_clients_carry_it_too(secret: str):
    headers = anyio.run(_sent_headers_async, "http://localhost:8002/api/gbp-parser")
    assert headers[internal_auth.INTERNAL_TOKEN_HEADER] == SECRET


@pytest.mark.parametrize(
    "url",
    [
        "https://api.mercadolibre.com/items",
        "http://localhost:8003/api/gbp-parser",  # another local service
        "http://localhost/api/catalogo",  # the MCP's in-process loopback base URL
        "http://evil.example:8002/api/gbp-parser",
        "http://localhost.evil.example:8002/api/gbp-parser",
    ],
)
def test_never_leaves_the_app_loopback(secret: str, url: str):
    assert internal_auth.INTERNAL_TOKEN_HEADER not in _sent_headers(url)


def test_no_token_configured_adds_nothing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", None)
    assert internal_auth.INTERNAL_TOKEN_HEADER not in _sent_headers("http://localhost:8002/api/gbp-parser")


def test_an_explicit_header_is_kept(secret: str):
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200))
    with httpx.Client(transport=transport) as client:
        client.get("http://localhost:8002/api/gbp-parser", headers={internal_auth.INTERNAL_TOKEN_HEADER: "other"})
    assert seen[0].headers[internal_auth.INTERNAL_TOKEN_HEADER] == "other"


def test_a_cron_style_call_passes_the_real_dependency(secret: str, db, monkeypatch: pytest.MonkeyPatch):
    """A script's plain httpx call from 127.0.0.1 reaches a localhost-only endpoint, with nothing changed in it."""
    import app.services.tipo_cambio_service as tipo_cambio_service
    from app.core.database import get_db
    from app.main import app as fastapi_app

    monkeypatch.setattr(tipo_cambio_service, "actualizar_tipo_cambio_bna", lambda db: {"ok": True})
    fastapi_app.dependency_overrides[get_db] = lambda: db

    async def call() -> httpx.Response:
        transport = ASGITransport(app=fastapi_app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8002") as client:
            return await client.post("/api/sync-tipo-cambio")

    try:
        response = anyio.run(call)
    finally:
        fastapi_app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {"ok": True}


class _CaptureAdapter:
    """requests transport adapter stand-in: records the prepared request."""

    def __init__(self) -> None:
        self.seen = []

    def send(self, request, **kwargs):
        import requests

        self.seen.append(request)
        response = requests.Response()
        response.status_code = 200
        response.request = request
        response._content = b"{}"
        return response

    def close(self) -> None:
        pass


def _requests_headers(url: str):
    import requests

    adapter = _CaptureAdapter()
    with requests.Session() as session:
        session.get_adapter = lambda url: adapter  # type: ignore[method-assign]
        session.post(url, json={})
    return adapter.seen[0].headers


def test_requests_callers_carry_the_token(secret: str):
    """22 callers (prearmado, sync_branches, sync_precios_ml...) use `requests`, not httpx."""
    assert _requests_headers("http://localhost:8002/api/gbp-parser")[internal_auth.INTERNAL_TOKEN_HEADER] == SECRET


@pytest.mark.parametrize("url", ["https://api.mercadolibre.com/items", "http://localhost:8003/api/gbp-parser"])
def test_requests_never_leave_the_app_loopback(secret: str, url: str):
    assert internal_auth.INTERNAL_TOKEN_HEADER not in _requests_headers(url)
