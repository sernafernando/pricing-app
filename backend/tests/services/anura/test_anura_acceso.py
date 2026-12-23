"""The web process's Anura access (stage 2): a refused refresh token is remembered until the process restarts, so
later plays never ask Keycloak again with it (like the worker, S5); a failure building the token client is an
AnuraError, never a raw exception with its text."""

from __future__ import annotations

from types import SimpleNamespace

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
    monkeypatch.setattr(acceso, "_web_rechazado", False)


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
