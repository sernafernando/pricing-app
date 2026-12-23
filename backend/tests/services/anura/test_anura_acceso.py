"""The web process's Anura access (stage 2): a refused refresh token is never sent again, and the web process never
requests a new one: it resumes by itself when the worker stored another; a failure building the token client is an
AnuraError, never a raw exception with its text."""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.services.anura import acceso
from app.services.anura.client import AnuraError, AnuraTokenError

CONFIG = SimpleNamespace(
    ANURA_CLIENT_ID="pricing",
    ANURA_CLIENT_PASSWORD="client-password-secret",
    ANURA_REFRESH_TOKEN="offline-refresh-secret",
    ANURA_API_URL="https://api.test/GCAPI/rest",
    ANURA_TOKEN_URL="https://sso.test/token",
)


class SinFila:
    def __enter__(self) -> "SinFila":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def get(self, *args, **kwargs) -> None:
        return None


@pytest.fixture(autouse=True)
def _web(monkeypatch):
    monkeypatch.setattr(acceso, "settings", CONFIG)
    monkeypatch.setattr(acceso, "_web_tokens", None)
    monkeypatch.setattr(acceso, "_web_rechazado", None)


def test_a_refused_token_is_asked_once_per_process(monkeypatch) -> None:
    pedidos: list[httpx.Request] = []

    def sso(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        return httpx.Response(400, json={"error": "invalid_grant"})

    monkeypatch.setattr(acceso, "_web_session_factory", lambda: SinFila())
    monkeypatch.setattr(acceso, "_web_transport", httpx.MockTransport(sso))

    for _ in range(3):
        with pytest.raises(AnuraTokenError):
            cliente = acceso.cliente_web()
            try:
                cliente.grabacion(1)
            finally:
                cliente.close()

    assert len(pedidos) == 1


def test_a_failure_reading_the_stored_token_is_an_anura_error(monkeypatch) -> None:
    def caida():
        raise RuntimeError("could not connect to 10.0.0.5 as pricing")

    monkeypatch.setattr(acceso, "_web_session_factory", caida)

    with pytest.raises(AnuraError) as raised:
        acceso.cliente_web()

    assert str(raised.value) == "Anura token: RuntimeError"
    assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_the_web_process_never_requests_a_token_and_resumes_with_the_one_the_worker_stored(monkeypatch) -> None:
    guardado = {"token": "offline-refresh-secret"}
    formularios: list[dict] = []

    def sso(request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        formularios.append(form)
        if form["refresh_token"] == "renewed":
            return httpx.Response(200, json={"access_token": "a", "expires_in": 300})
        return httpx.Response(400, json={"error": "invalid_grant"})

    monkeypatch.setattr(acceso, "_web_session_factory", lambda: SinFila())
    monkeypatch.setattr(acceso, "_web_transport", httpx.MockTransport(sso))
    monkeypatch.setattr(acceso.credencial, "refresh_vigente", lambda db, env: guardado["token"])
    acceso.cliente_web().close()
    for _ in range(2):
        with pytest.raises(AnuraTokenError):
            acceso._WebTokens().access_token()
    guardado["token"] = "renewed"

    assert acceso._WebTokens().access_token() == "a"
    assert [f["refresh_token"] for f in formularios] == ["offline-refresh-secret", "renewed"]
    assert {f["grant_type"] for f in formularios} == {"refresh_token"}


def test_the_configured_token_is_optional(monkeypatch) -> None:
    monkeypatch.setattr(acceso, "settings", SimpleNamespace(**{**vars(CONFIG), "ANURA_REFRESH_TOKEN": None}))
    assert acceso.configurado() is True
    monkeypatch.setattr(acceso, "settings", SimpleNamespace(**{**vars(CONFIG), "ANURA_CLIENT_ID": None}))
    assert acceso.configurado() is False
