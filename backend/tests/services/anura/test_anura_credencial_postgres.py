"""The refresh token Anura rotates to is kept in Pricing (anura-etapa1 S5, gbs note 2 on #2457).

When Keycloak answers a refresh with a different refresh token, the worker persists it (one secret row, never logged)
and uses it on the next start; a new `ANURA_REFRESH_TOKEN` loaded by the owner in the .env wins over the stored one."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Iterator
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraCredencial
from app.services.anura import acceso, credencial
from app.workers.handlers import anura_llamadas as module
from app.workers.handlers.anura_llamadas import AnuraLlamadasHandler
from tests.services.sell._schema import throwaway_schema

ENV = "offline-refresh-from-env"


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("anura_credencial", [AnuraCredencial.__table__]) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(pg: Engine) -> Iterator[None]:
    yield
    with pg.begin() as conn:
        conn.execute(text("TRUNCATE anura_credencial"))


def _rotating_sso(sent: list[str], answers: list[str]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(parse_qs(request.content.decode())["refresh_token"][0])
        return httpx.Response(200, json={"access_token": "a", "expires_in": 300, "refresh_token": answers.pop(0)})

    return httpx.MockTransport(handler)


def _handler(pg: Engine, monkeypatch, transport: httpx.MockTransport, env: str = ENV) -> AnuraLlamadasHandler:
    monkeypatch.setattr(
        module,
        "settings",
        SimpleNamespace(
            ANURA_CLIENT_ID="pricing",
            ANURA_CLIENT_PASSWORD="client-password-secret",
            ANURA_REFRESH_TOKEN=env,
            ANURA_API_URL="https://api.test/GCAPI/rest",
            ANURA_TOKEN_URL="https://sso.test/token",
        ),
    )
    return AnuraLlamadasHandler(session_factory=lambda: Session(pg), token_transport=transport)


@pytest.mark.postgres
def test_a_rotated_refresh_token_is_persisted_and_used_after_a_restart(pg: Engine, monkeypatch, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    sent: list[str] = []
    transport = _rotating_sso(sent, ["rotated-1", "rotated-2"])

    _handler(pg, monkeypatch, transport)._token_source().access_token()
    with Session(pg) as db:
        assert credencial.refresh_vigente(db, ENV) == "rotated-1"

    # A new worker process: it starts from the stored token, not the .env one.
    _handler(pg, monkeypatch, transport)._token_source().access_token()

    assert sent == [ENV, "rotated-1"]
    with Session(pg) as db:
        row = db.get(AnuraCredencial, 1)
        assert (row.refresh_token, row.origen_env) == ("rotated-2", credencial.huella(ENV))
    assert not any(secret in caplog.text for secret in (ENV, "rotated-1", "rotated-2"))


@pytest.mark.postgres
def test_a_token_rotated_by_the_web_process_is_used_by_the_worker_next_refresh(pg: Engine, monkeypatch) -> None:
    # Stage 2: the web process (recordings) and the worker share the refresh token through anura_credencial.
    sent: list[str] = []
    transport = _rotating_sso(sent, ["worker-1", "web-1", "worker-2"])
    worker = _handler(pg, monkeypatch, transport)._token_source()
    web = acceso.construir_tokens(lambda: Session(pg), transport=transport, config=module.settings)
    worker.access_token()
    web.access_token()  # starts from worker-1 and rotates it to web-1
    worker.invalidate()

    worker.access_token()

    assert sent == [ENV, "worker-1", "web-1"]
    with Session(pg) as db:
        assert credencial.refresh_vigente(db, ENV) == "worker-2"


@pytest.mark.postgres
def test_a_new_env_token_wins_over_the_stored_one(pg: Engine, monkeypatch) -> None:
    with Session(pg) as db:
        credencial.guardar_rotado(db, ENV, "rotated-old")
    sent: list[str] = []

    _handler(pg, monkeypatch, _rotating_sso(sent, ["x"]), env="new-env-token")._token_source().access_token()

    assert sent == ["new-env-token"]


@pytest.mark.postgres
def test_without_a_stored_token_the_env_one_is_used(pg: Engine) -> None:
    with Session(pg) as db:
        assert credencial.refresh_vigente(db, ENV) == ENV
