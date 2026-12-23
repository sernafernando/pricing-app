"""Anura's access renews itself (anura-token-automatico), against a fake SSO and a real Postgres.

Anura disables the API when the client_credentials (offline) request is repeated, so what matters most here is how many
of those requests leave Pricing: every test counts them. The attempt is committed before the request."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Iterator, Optional
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraCredencial, AnuraRenovacion
from app.services.anura import credencial, renovacion
from app.workers.context import WorkerContext
from app.workers.handlers import anura_llamadas
from tests.services.sell._schema import throwaway_schema

ENV = "offline-refresh-from-env"
CLAVE = "client-password-secret"
NOW = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)
NOCHE = datetime(2026, 12, 24, 5, 30, tzinfo=UTC)  # 02:30 in Buenos Aires
DIA = timedelta(hours=24)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("anura_renov", [AnuraCredencial.__table__, AnuraRenovacion.__table__]) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(pg: Engine) -> Iterator[None]:
    yield
    with pg.begin() as conn:
        conn.execute(text("TRUNCATE anura_credencial, anura_renovacion"))


class Sso:
    """A fake Anura SSO: `pedidos` counts the offline-token requests; every refresh rotates the token."""

    def __init__(self, pg: Engine, offline: Optional[list] = None, refresh: Optional[list] = None) -> None:
        self.pg = pg
        self.offline = offline if offline is not None else []
        self.refresh = refresh if refresh is not None else []
        self.pedidos = 0
        self.refrescos: list[str] = []
        self.transport = httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if form["grant_type"] == "client_credentials":
            assert form["scope"] == "offline_access"
            with Session(self.pg) as db:  # another connection already sees the attempt: it was committed first
                assert db.get(AnuraRenovacion, 1).intento_at is not None
            self.pedidos += 1
            respuesta = self.offline.pop(0) if self.offline else None
            if isinstance(respuesta, BaseException):
                raise respuesta
            return respuesta or httpx.Response(200, json={"access_token": "a", "refresh_token": f"new-{self.pedidos}"})
        self.refrescos.append(form["refresh_token"])
        respuesta = self.refresh.pop(0) if self.refresh else None
        if respuesta is not None:
            return respuesta
        body = {"access_token": "a", "expires_in": 300, "refresh_token": form["refresh_token"] + "-r"}
        return httpx.Response(200, json=body)


def _config(env: Optional[str] = ENV) -> SimpleNamespace:
    return SimpleNamespace(
        ANURA_CLIENT_ID="pricing",
        ANURA_CLIENT_PASSWORD=CLAVE,
        ANURA_REFRESH_TOKEN=env,
        ANURA_TOKEN_URL="https://sso.test/token",
        ANURA_RENOVAR_DIAS=18,
    )


def _renovar(pg, sso, now=NOW, *, env=ENV, rechazado=ENV, alertas=None) -> str:
    alertar = (lambda m: alertas.append(m) or "sent") if alertas is not None else (lambda m: "sent")
    return renovacion.renovar(
        lambda: Session(pg, autoflush=False),
        _config(env),
        rechazado=rechazado,
        now=lambda: now,
        transport=sso.transport,
        alertar=alertar,
    ).estado


def _vigente(pg: Engine, env: Optional[str] = ENV) -> str:
    with Session(pg) as db:
        return credencial.refresh_vigente(db, env)


def _rechazo(codigo: str = "invalid_grant", status: int = 400) -> httpx.Response:
    return httpx.Response(status, json={"error": codigo, "error_description": f"Refused\n{CLAVE}"})


def test_a_refused_token_is_replaced_by_a_new_one_that_was_tried_first(pg: Engine, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    sso, alertas = Sso(pg), []

    assert _renovar(pg, sso, alertas=alertas) == renovacion.RENOVADA

    assert (sso.pedidos, sso.refrescos, alertas) == (1, ["new-1"], [])
    assert _vigente(pg) == "new-1-r"
    with Session(pg) as db:
        estado, cred = db.get(AnuraRenovacion, 1), db.get(AnuraCredencial, 1)
        assert (estado.fallos_seguidos, estado.candidato, estado.renovado_at) == (0, None, NOW)
        assert cred.sesion_desde == NOW
    assert not any(s in caplog.text for s in (ENV, CLAVE, "new-1"))


def test_without_a_configured_token_it_gets_one_and_uses_it(pg: Engine) -> None:
    sso = Sso(pg)
    assert _renovar(pg, sso, env=None, rechazado="") == renovacion.RENOVADA
    assert _vigente(pg, None) == "new-1-r"


def test_a_token_loaded_by_hand_wins_over_the_renewed_one(pg: Engine) -> None:
    _renovar(pg, Sso(pg))
    assert _vigente(pg, "loaded-by-hand") == "loaded-by-hand"


def test_removing_the_configured_token_keeps_using_the_stored_one(pg: Engine) -> None:
    _renovar(pg, Sso(pg))
    assert _vigente(pg, None) == "new-1-r"


def test_a_crash_between_the_attempt_and_the_answer_counts_as_an_attempt(pg: Engine) -> None:
    sso, alertas = Sso(pg, offline=[KeyboardInterrupt(), KeyboardInterrupt()]), []
    with pytest.raises(KeyboardInterrupt):
        _renovar(pg, sso)

    assert _renovar(pg, sso, NOW + timedelta(minutes=5), alertas=alertas) == renovacion.ESPERA
    assert _renovar(pg, sso, NOW + DIA - timedelta(seconds=1), alertas=alertas) == renovacion.ESPERA
    assert (sso.pedidos, alertas) == (1, [])

    with pytest.raises(KeyboardInterrupt):
        _renovar(pg, sso, NOW + DIA)
    assert _renovar(pg, sso, NOW + 5 * DIA, alertas=alertas) == renovacion.DETENIDA
    assert sso.pedidos == 2
    assert len(alertas) == 1


def test_repeated_failures_stop_at_two_requests_and_alert_once(pg: Engine, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    sso, alertas = Sso(pg, offline=[_rechazo() for _ in range(9)]), []

    estados = [_renovar(pg, sso, NOW + timedelta(hours=h), alertas=alertas) for h in range(0, 24 * 10, 3)]

    assert sso.pedidos == 2
    assert estados[0] == estados[8] == renovacion.FALLO
    assert set(estados[1:8]) == {renovacion.ESPERA} and set(estados[9:]) == {renovacion.DETENIDA}
    assert alertas == [renovacion.ALERTA_DETENIDA]
    assert "invalid_grant: Refused" in caplog.text
    assert CLAVE not in caplog.text and ENV not in caplog.text


@pytest.mark.parametrize("respuesta", [httpx.Response(429), httpx.Response(503), httpx.ConnectTimeout("x")])
def test_a_transient_failure_of_the_request_also_waits_a_day(pg: Engine, respuesta) -> None:
    sso = Sso(pg, offline=[respuesta])
    assert _renovar(pg, sso) == renovacion.FALLO
    assert _renovar(pg, sso, NOW + timedelta(hours=23)) == renovacion.ESPERA
    assert sso.pedidos == 1
    assert _renovar(pg, sso, NOW + DIA) == renovacion.RENOVADA


@pytest.mark.parametrize("codigo", ["invalid_client", "unauthorized_client"])
def test_a_disabled_client_or_a_wrong_password_alerts_at_the_first_failure(pg: Engine, codigo: str) -> None:
    sso, alertas = Sso(pg, offline=[_rechazo(codigo, 401)]), []
    for minutos in (0, 5, 10):
        _renovar(pg, sso, NOW + timedelta(minutes=minutos), alertas=alertas)
    assert (sso.pedidos, alertas) == (1, [renovacion.ALERTA_CREDENCIALES])


def test_an_alert_that_was_not_sent_is_sent_on_a_later_run(pg: Engine) -> None:
    sso, enviados = Sso(pg, offline=[_rechazo("invalid_client", 401)]), []
    respuestas = ["failed: ConnectError", "sent"]
    for minutos in (0, 5, 10):
        renovacion.renovar(
            lambda: Session(pg),
            _config(),
            rechazado=ENV,
            now=lambda: NOW + timedelta(minutes=minutos),
            transport=sso.transport,
            alertar=lambda m: enviados.append(m) or respuestas.pop(0),
        )
    assert len(enviados) == 2


def test_two_workers_at_once_send_one_request(pg: Engine) -> None:
    dentro, seguir = threading.Event(), threading.Event()
    sso = Sso(pg)

    def lento(request: httpx.Request) -> httpx.Response:
        dentro.set()
        assert seguir.wait(10)
        return sso(request)

    estados: list[str] = []
    uno = SimpleNamespace(transport=httpx.MockTransport(lento))
    hilo = threading.Thread(target=lambda: estados.append(_renovar(pg, uno)))
    hilo.start()
    assert dentro.wait(10)
    segundo = _renovar(pg, sso)
    seguir.set()
    hilo.join(10)

    assert (segundo, estados, sso.pedidos) == (renovacion.ESPERA, [renovacion.RENOVADA], 1)
    # Its next run finds the token the other one stored.
    assert _renovar(pg, sso, NOW + timedelta(minutes=5)) == renovacion.YA_RENOVADA
    assert sso.pedidos == 1


def test_a_new_token_that_could_not_be_tried_yet_is_kept_and_never_requested_again(pg: Engine) -> None:
    sso = Sso(pg, refresh=[httpx.Response(429), httpx.Response(502)])
    assert _renovar(pg, sso) == renovacion.ESPERA
    assert _vigente(pg) == ENV  # not in use until it works
    assert _renovar(pg, sso, NOW + timedelta(minutes=5)) == renovacion.ESPERA
    assert _renovar(pg, sso, NOW + timedelta(minutes=10)) == renovacion.RENOVADA
    assert (sso.pedidos, _vigente(pg)) == (1, "new-1-r")


def test_a_new_token_that_does_not_work_is_a_failure_and_keeps_the_old_one(pg: Engine) -> None:
    sso = Sso(pg, refresh=[_rechazo()])
    assert _renovar(pg, sso, rechazado=None) == renovacion.FALLO
    assert _vigente(pg) == ENV
    assert _renovar(pg, sso, NOW + timedelta(hours=1)) == renovacion.ESPERA
    assert sso.pedidos == 1


def test_a_token_loaded_by_hand_restarts_the_failure_count_but_not_the_daily_limit(pg: Engine) -> None:
    sso = Sso(pg, offline=[_rechazo(), _rechazo()])
    _renovar(pg, sso)
    _renovar(pg, sso, NOW + DIA)
    otro = {"env": "loaded-by-hand", "rechazado": "loaded-by-hand"}
    assert _renovar(pg, sso, NOW + DIA + timedelta(hours=1), **otro) == renovacion.ESPERA
    assert _renovar(pg, sso, NOW + 2 * DIA, **otro) == renovacion.RENOVADA
    assert sso.pedidos == 3


def _toca(pg: Engine, now: datetime, env: Optional[str] = ENV) -> bool:
    with Session(pg) as db:
        return renovacion.toca_adelantar(db, _config(env), now)


def test_it_renews_ahead_only_near_the_end_and_in_the_quiet_hours(pg: Engine) -> None:
    assert _toca(pg, NOCHE) is False  # nothing stored: its age is unknown
    with Session(pg) as db:
        credencial.guardar_rotado(db, ENV, "r1", now=NOCHE - timedelta(days=18))
        credencial.guardar_rotado(db, ENV, "r2", now=NOCHE)  # a rotation does not make the session younger
    assert _toca(pg, NOCHE) is True
    assert _toca(pg, NOCHE - timedelta(days=1)) is False
    assert _toca(pg, NOCHE + timedelta(hours=8)) is False
    assert _toca(pg, NOCHE, "loaded-by-hand") is False  # the stored one is not in use

    assert _renovar(pg, Sso(pg), NOCHE, rechazado=None) == renovacion.RENOVADA
    assert _toca(pg, NOCHE) is False


def test_a_token_waiting_to_be_tried_is_tried_at_any_hour(pg: Engine) -> None:
    _renovar(pg, Sso(pg, refresh=[httpx.Response(429)]), rechazado=None)
    assert _toca(pg, NOW) is True


def test_a_late_rotation_of_the_old_token_never_replaces_the_renewed_one(pg: Engine) -> None:
    with Session(pg) as db:
        credencial.guardar_rotado(db, ENV, "old")
    _renovar(pg, Sso(pg), rechazado="old")
    with Session(pg) as db:  # the web process refreshed from "old" while the worker was renewing
        assert credencial.guardar_rotado(db, ENV, "old-r", desde="old") is False
    assert _vigente(pg) == "new-1-r"


def _worker(pg: Engine, monkeypatch, sso: Sso, reloj: dict, alertas: list[str]):
    """The real handler over the fake SSO; the sync only asks for the access token."""
    config = SimpleNamespace(**vars(_config()), ANURA_API_URL="https://api.test", is_dev_or_test=False)
    monkeypatch.setattr(anura_llamadas, "settings", config)
    monkeypatch.setattr(anura_llamadas, "send_to_owner", lambda m: alertas.append(m) or "sent")
    monkeypatch.setattr(anura_llamadas, "sincronizar", lambda sf, client, **kw: {"token": client.access_token()})
    handler = anura_llamadas.AnuraLlamadasHandler(
        client_factory=lambda tokens: tokens,
        session_factory=lambda: Session(pg, autoflush=False),
        now=lambda: reloj["now"],
        token_transport=sso.transport,
    )
    return lambda: handler.run(WorkerContext(deadline=reloj["now"] + timedelta(seconds=240)))


def test_the_first_run_after_the_deploy_renews_the_dead_session_by_itself(pg: Engine, monkeypatch) -> None:
    with pg.begin() as conn:  # the row as production has it: rotated by the previous version, no start date
        conn.execute(
            text("INSERT INTO anura_credencial (id, refresh_token, origen_env) VALUES (1, 'dead', :o)"),
            {"o": credencial.huella(ENV)},
        )
    sso, alertas = Sso(pg, refresh=[_rechazo()]), []
    run = _worker(pg, monkeypatch, sso, {"now": NOW}, alertas)

    first, second = run(), run()

    assert first.success and second.success
    assert first.detail == second.detail == {"token": "a", "acceso_renovado_at": NOW.isoformat()}
    assert (sso.pedidos, sso.refrescos[:3], alertas) == (1, ["dead", "new-1", "new-1-r"], [])


def test_renewing_ahead_never_interrupts_the_calls(pg: Engine, monkeypatch) -> None:
    with Session(pg) as db:
        credencial.guardar_rotado(db, ENV, "old", now=NOCHE - timedelta(days=18))
    sso, reloj = Sso(pg, offline=[_rechazo()]), {"now": NOCHE}
    run = _worker(pg, monkeypatch, sso, reloj, [])

    assert [run().success for _ in range(3)] == [True] * 3  # the request failed: the old token stays in use
    assert sso.pedidos == 1
    reloj["now"] = NOCHE + DIA
    assert run().detail["acceso_renovado_at"] == reloj["now"].isoformat()
    assert (sso.pedidos, _vigente(pg)) == (2, "new-2-r")


def test_a_429_on_the_refresh_never_requests_a_new_token(pg: Engine, monkeypatch) -> None:
    sso = Sso(pg, refresh=[httpx.Response(429)])
    run = _worker(pg, monkeypatch, sso, {"now": NOW}, [])
    assert run().error == "Anura token: HTTP 429"
    assert run().success is True
    assert (sso.pedidos, sso.refrescos) == (0, [ENV, ENV])
