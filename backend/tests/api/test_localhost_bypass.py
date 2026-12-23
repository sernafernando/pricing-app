"""The "localhost" access of internal scripts (`get_user_or_localhost` / `get_admin_or_localhost`).

In production every internet request reaches uvicorn from nginx on the same host (cloudflared -> nginx -> uvicorn),
so its peer address is a localhost one. A localhost peer therefore proves nothing: anonymous access needs the internal
service token (`X-Internal-Token`, `settings.INTERNAL_SERVICE_TOKEN`), and a request that came through the proxy
(any forwarding header) is never internal, token or not.
"""

from typing import Iterator, Optional

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.api.deps import get_admin_or_localhost, get_user_or_localhost
from app.core.config import settings
from app.core.database import get_async_db, get_db
from app.main import app
from app.models.usuario import Usuario

SECRET = "test-internal-token-0123456789abcdef"
LOCAL_PEER = ("127.0.0.1", 51000)

# Every endpoint behind the localhost dependencies (method, path).
PROTECTED = [
    ("post", "/api/sync"),
    ("post", "/api/sync-ml"),
    ("post", "/api/sync-iva"),
    ("post", "/api/sync-sheets"),
    ("post", "/api/sync-tipo-cambio"),
    ("post", "/api/recalcular-markups"),
    ("get", "/api/gbp-parser"),
    ("post", "/api/gbp-parser"),
]

# What nginx / cloudflared add to a request they forward.
PROXY_HEADERS = [
    {"X-Forwarded-For": "203.0.113.7"},
    {"X-Forwarded-For": "203.0.113.7, ::1"},
    {"X-Real-IP": "203.0.113.7"},
    {"Forwarded": "for=203.0.113.7"},
    {"CF-Connecting-IP": "203.0.113.7"},
    {"CF-Ray": "8a1b2c3d4e5f-EZE"},
]


@pytest.fixture()
def secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", SECRET, raising=False)
    return SECRET


def _local_client(db) -> Iterator[TestClient]:
    def _override_db():
        yield db

    async def _override_async_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_async_db] = _override_async_db
    with TestClient(app, raise_server_exceptions=False, client=LOCAL_PEER) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def local(db) -> Iterator[TestClient]:
    """The real app, called from a localhost peer (as nginx and the crons both are in production)."""
    yield from _local_client(db)


class TestRealEndpoints:
    @pytest.mark.parametrize("method,path", PROTECTED)
    def test_anonymous_local_peer_without_token_is_401(self, local: TestClient, secret: str, method: str, path: str):
        assert getattr(local, method)(path).status_code == 401

    @pytest.mark.parametrize("method,path", PROTECTED)
    @pytest.mark.parametrize("proxy", PROXY_HEADERS, ids=lambda h: next(iter(h)))
    def test_proxied_request_is_401_even_with_the_token(
        self, local: TestClient, secret: str, method: str, path: str, proxy: dict
    ):
        response = getattr(local, method)(path, headers={**proxy, "X-Internal-Token": secret})
        assert response.status_code == 401

    @pytest.mark.parametrize("method,path", PROTECTED)
    def test_wrong_token_is_401(self, local: TestClient, secret: str, method: str, path: str):
        assert getattr(local, method)(path, headers={"X-Internal-Token": "nope"}).status_code == 401

    @pytest.mark.parametrize("method,path", PROTECTED)
    def test_no_token_configured_means_no_anonymous_access(
        self, local: TestClient, monkeypatch: pytest.MonkeyPatch, method: str, path: str
    ):
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", None, raising=False)
        assert getattr(local, method)(path, headers={"X-Internal-Token": ""}).status_code == 401

    def test_sync_tipo_cambio_runs_for_the_internal_token(
        self, local: TestClient, secret: str, monkeypatch: pytest.MonkeyPatch
    ):
        import app.services.tipo_cambio_service as tipo_cambio_service

        calls = []
        monkeypatch.setattr(
            tipo_cambio_service, "actualizar_tipo_cambio_bna", lambda db: calls.append(db) or {"ok": True}
        )
        response = local.post("/api/sync-tipo-cambio", headers={"X-Internal-Token": secret})
        assert response.status_code == 200
        assert response.json() == {"ok": True}
        assert len(calls) == 1


# A tiny app with only the two dependencies: what each one returns, without the endpoints' work.
probe = FastAPI()


@probe.get("/user")
def _user(usuario: Optional[Usuario] = Depends(get_user_or_localhost)) -> dict:
    return {"usuario": usuario.username if usuario else None}


@probe.get("/admin")
def _admin(usuario: Optional[Usuario] = Depends(get_admin_or_localhost)) -> dict:
    return {"usuario": usuario.username if usuario else None}


@pytest.fixture()
def probe_client(db):
    def _override_async_db():
        yield db

    probe.dependency_overrides[get_async_db] = _override_async_db

    def make(peer=LOCAL_PEER) -> TestClient:
        return TestClient(probe, raise_server_exceptions=False, client=peer)

    yield make
    probe.dependency_overrides.clear()


class TestDependencies:
    @pytest.mark.parametrize("path", ["/user", "/admin"])
    def test_direct_local_peer_with_the_token_is_the_anonymous_service(self, probe_client, secret: str, path: str):
        response = probe_client().get(path, headers={"X-Internal-Token": secret})
        assert response.status_code == 200
        assert response.json() == {"usuario": None}

    @pytest.mark.parametrize("path", ["/user", "/admin"])
    def test_remote_peer_with_the_token_is_401(self, probe_client, secret: str, path: str):
        response = probe_client(("198.51.100.4", 40000)).get(path, headers={"X-Internal-Token": secret})
        assert response.status_code == 401

    @pytest.mark.parametrize("path", ["/user", "/admin"])
    @pytest.mark.parametrize("proxy", PROXY_HEADERS, ids=lambda h: next(iter(h)))
    def test_proxied_with_token_is_401(self, probe_client, secret: str, path: str, proxy: dict):
        response = probe_client().get(path, headers={**proxy, "X-Internal-Token": secret})
        assert response.status_code == 401

    def test_proxied_admin_login_still_works(self, probe_client, secret: str, admin_user, admin_auth_headers):
        headers = {**admin_auth_headers, "X-Forwarded-For": "203.0.113.7"}
        response = probe_client().get("/admin", headers=headers)
        assert response.status_code == 200
        assert response.json() == {"usuario": admin_user.username}

    def test_proxied_non_admin_login_is_403_on_admin(self, probe_client, secret: str, auth_headers):
        response = probe_client().get("/admin", headers={**auth_headers, "X-Forwarded-For": "203.0.113.7"})
        assert response.status_code == 403

    def test_proxied_login_still_works_on_user(self, probe_client, secret: str, active_user, auth_headers):
        response = probe_client().get("/user", headers={**auth_headers, "X-Real-IP": "203.0.113.7"})
        assert response.status_code == 200
        assert response.json() == {"usuario": active_user.username}

    def test_local_invalid_jwt_is_401_without_the_service_token(self, probe_client, secret: str):
        response = probe_client().get("/user", headers={"Authorization": "Bearer not-a-jwt"})
        assert response.status_code == 401

    def test_token_is_compared_in_constant_time(self):
        assert deps._token_interno_valido(SECRET, SECRET) is True
        assert deps._token_interno_valido(SECRET, SECRET[:-1]) is False
        assert deps._token_interno_valido(None, "") is False
        assert deps._token_interno_valido("", "") is False
