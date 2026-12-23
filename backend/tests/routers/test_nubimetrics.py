"""`GET /api/nubimetrics/mercado` (handoffs/nubimetrics-plan.md PR1, owner L3 (a)): market rotation of a product, for
users with `nubimetrics.ver`, served from a DB cache so the same search never costs the company's quota twice.

The server is mocked at the HTTP layer with the answer it gave on 09/12 for "hex s" + MIKROTIK (captured, trimmed to
8 listings, window 2026-11-01..2026-12-08 = 38 days).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest

from app.core.config import settings
from app.core.security import create_access_token
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.alerta import Alerta
from app.models.configuracion import Configuracion
from app.models.nubimetrics import NubimetricsCache, NubimetricsCupo
from app.services import nubimetrics_cliente as nc
from app.services import nubimetrics_estado, nubimetrics_mercado, nubimetrics_nuestros
from app.routers.nubimetrics import CREDENCIALES, FALLA, LIMITE
from tests._nubimetrics_servidor import Servidor, _explorador, _limite, _sse, _sse_de

MERCADO = "/api/nubimetrics/mercado"
HEX_S = {"titulo": "hex s", "marca": "MIKROTIK"}
ESTADO = "/api/nubimetrics/estado"


def _cupo(db, pedidos: int, clave: str = "nubimetrics_llamadas_por_dia") -> None:
    db.merge(Configuracion(clave=clave, valor=str(pedidos)))
    db.commit()


def _con(monkeypatch, *respuestas: str) -> Servidor:
    s = Servidor(*respuestas)
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(s))
    return s


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(nc, "_dormir", lambda _s: None)
    nc.reiniciar_estado()


# Our products by EAN/model (`nubimetrics_nuestros`): its SQL is Postgres' and pinned in
# tests/services/test_nubimetrics_nuestros.py; here, products 455 (the hEX S, by EAN) and none else.
NUESTRO_HEX_S = {"item_id": 455, "codigo": "691044647308", "descripcion": "ROUTER MIKROTIK HEX S"}


@pytest.fixture(autouse=True)
def nuestros(monkeypatch) -> list:
    leidos: list = []

    def marcar(_db, modelos):
        leidos.append([m["modelo"] for m in modelos])
        for m in modelos:
            m["nuestro"] = NUESTRO_HEX_S if "0691044647308" in m["gtins"] else None

    monkeypatch.setattr(nubimetrics_nuestros, "marcar", marcar)
    return leidos


@pytest.fixture()
def servidor(monkeypatch):
    s = Servidor(*[_explorador()] * 5)
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(s))
    monkeypatch.setattr(nc, "_dormir", lambda _s: None)
    nc.reiniciar_estado()
    return s


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "nubimetrics.ver")


@pytest.fixture()
def config(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "nubimetrics.config")


def _llamadas(servidor: Servidor) -> int:
    return servidor.metodos().count("tools/call")


def test_needs_nubimetrics_ver(client, auth_headers, servidor):
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 403
    assert servidor.pedidos == []


def test_returns_each_listing_and_a_summary_per_model_with_units_per_day(client, auth_headers, servidor, ver):
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.status_code == 200, r.text
    datos = r.json()

    assert (datos["desde"], datos["hasta"], datos["dias"]) == ("2026-11-01", "2026-12-08", 38)
    assert datos["total_publicaciones"] == 98
    assert datos["aproximado"] is True
    assert len(datos["publicaciones"]) == 8
    primera = datos["publicaciones"][0]
    assert primera["unidades"] == 27 and primera["precio"] == 134000.0
    assert (primera["modelo"], primera["gtin"]) == ("E60IUGSHEXS2025", "4752224009753")

    hex_s = next(m for m in datos["modelos"] if m["modelo"] == "E60IUGSHEXS2025")
    assert hex_s["publicaciones"] == 4 and hex_s["vendedores"] == 3
    assert hex_s["unidades"] == 27 + 22 + 21 + 18
    assert hex_s["unidades_por_dia"] == pytest.approx(88 / 38, abs=0.01)
    assert (hex_s["precio_min"], hex_s["precio_max"]) == (127750.0, 146800.0)
    assert hex_s["gtins"] == ["0691044647308", "4752224009753"]
    # The models come with the most units first.
    assert datos["modelos"][0]["modelo"] == "E60IUGSHEXS2025"

    pedido = servidor.pedidos[-1].read()
    assert b'"sort_by":"units"' in pedido.replace(b" ", b"")


def test_each_model_says_whether_it_is_one_of_our_products_read_live_never_cached(
    client, auth_headers, servidor, ver, db, nuestros
):
    for _ in range(2):
        datos = client.get(MERCADO, headers=auth_headers, params=HEX_S).json()
        por_modelo = {m["modelo"]: m["nuestro"] for m in datos["modelos"]}
        assert por_modelo["E60IUGSHEXS2025"] == NUESTRO_HEX_S
        assert por_modelo["RB5009UGSIN"] is None

    # Read on both answers, the second one from the cache; only Nubimetrics' answer is stored.
    assert len(nuestros) == 2 and _llamadas(servidor) == 1
    guardado = db.query(NubimetricsCache).one()
    assert "nuestro" not in json.dumps(guardado.respuesta)


def test_the_same_search_is_served_from_the_cache_even_when_asked_to_refresh_within_the_hour(
    client, auth_headers, servidor, ver
):
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    # Same search, written differently: same cache row.
    otra = {"titulo": "  HEX S ", "marca": "mikrotik"}
    assert client.get(MERCADO, headers=auth_headers, params=otra).status_code == 200
    assert client.get(MERCADO, headers=auth_headers, params={**HEX_S, "actualizar": True}).status_code == 200
    assert _llamadas(servidor) == 1


def test_an_expired_or_hour_old_answer_is_fetched_again(client, auth_headers, servidor, ver, db):
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    fila = db.query(NubimetricsCache).one()
    fila.obtenido_en = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    assert client.get(MERCADO, headers=auth_headers, params={**HEX_S, "actualizar": True}).status_code == 200
    assert _llamadas(servidor) == 2

    fila = db.query(NubimetricsCache).one()
    fila.vence_en = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert _llamadas(servidor) == 3


def test_the_daily_budget_is_kept_new_searches_wait_cached_ones_still_answer(client, auth_headers, servidor, ver, db):
    _cupo(db, 3)  # a first search sends 3 requests: initialize, notification, call
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    r = client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax", "marca": "MIKROTIK"})
    assert r.status_code == 429
    assert "cupo diario" in r.json()["error"]["message"]
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert len(servidor.pedidos) == 3


def test_the_hourly_budget_is_kept_too(client, auth_headers, servidor, ver, db):
    _cupo(db, 3, "nubimetrics_llamadas_por_hora")
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    r = client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax"})
    assert r.status_code == 429 and "esta hora" in r.json()["error"]["message"]
    assert len(servidor.pedidos) == 3


def test_the_budget_counts_every_request_sent_refreshes_included(client, auth_headers, servidor, ver, config, db):
    _cupo(db, 4)
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    fila = db.query(NubimetricsCache).one()
    fila.obtenido_en = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    # The refresh's initialize takes the 4th unit; its notification finds none left and is not sent.
    assert client.get(MERCADO, headers=auth_headers, params={**HEX_S, "actualizar": True}).status_code == 429
    assert len(servidor.pedidos) == 4
    assert client.get(ESTADO, headers=auth_headers).json()["usadas_hoy"] == 4


def test_a_failed_call_spends_its_requests_and_counts_as_failed(client, auth_headers, ver, config, db, monkeypatch):
    s = _con(monkeypatch, _sse_de({"jsonrpc": "2.0", "id": 2, "error": {"message": "boom"}}))
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 502
    hoy = client.get(ESTADO, headers=auth_headers).json()["uso"][0]
    assert (hoy["llamadas"], hoy["fallidas"]) == (len(s.pedidos), 1)
    assert db.query(NubimetricsCache).count() == 0


def test_an_answer_with_an_unexpected_shape_is_refused_and_not_stored(client, auth_headers, ver, db, monkeypatch):
    raro = {"total": 1, "publications": [{"title": "hex s", "units": "muchas"}]}
    _con(monkeypatch, _sse_de({"jsonrpc": "2.0", "id": 2, "result": {"structuredContent": raro}}))
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.status_code == 502 and r.json()["error"]["message"] == FALLA
    assert db.query(NubimetricsCache).count() == 0


def test_no_database_transaction_is_held_while_nubimetrics_answers(client, auth_headers, ver, db, monkeypatch):
    abiertas = []
    s = Servidor(_explorador(), al_llamar=lambda: abiertas.append(db.in_transaction()))
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(s))
    nc.reiniciar_estado()
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert abiertas == [False]


def test_without_the_key_it_says_so_and_calls_nothing(client, auth_headers, servidor, ver, monkeypatch):
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", None)
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.status_code == 503
    assert r.json()["error"]["message"] == "Nubimetrics no está configurado"
    assert servidor.pedidos == []


def test_a_title_shorter_than_two_letters_is_refused(client, auth_headers, servidor, ver):
    assert client.get(MERCADO, headers=auth_headers, params={"titulo": "x"}).status_code == 422
    assert servidor.pedidos == []


def test_the_default_budgets_are_100_a_day_and_15_an_hour(client, auth_headers, servidor, ver, config):
    estado = client.get(ESTADO, headers=auth_headers).json()
    assert (estado["llamadas_por_dia"], estado["llamadas_por_hora"]) == (100, 15)


def test_a_refused_key_turns_the_integration_off_alerts_the_admins_and_stops_calling(
    client, auth_headers, ver, db, monkeypatch
):
    s = _con(monkeypatch, _sse("invalid_credentials.sse"))
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 502
    r = client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax"})
    assert r.status_code == 503
    assert "apagado" in r.json()["error"]["message"]
    assert _llamadas(s) == 1
    alerta = db.query(Alerta).one()
    assert alerta.roles_destinatarios == ["ADMIN"] and alerta.activo
    assert "Invalid credentials" in alerta.mensaje


def test_an_http_429_turns_it_off_and_alerts_once(client, auth_headers, ver, db, monkeypatch):
    s = Servidor()
    s.llamadas = []

    def responder(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["method"] == "tools/call":
            s.pedidos.append(request)
            return httpx.Response(429)
        return s(request)

    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(responder))
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 429
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 503
    assert db.query(Alerta).count() == 1


def test_a_rate_limit_turns_it_off_and_lowers_the_hourly_cap_under_the_limit_it_states(
    client, auth_headers, ver, config, db, monkeypatch
):
    _cupo(db, 100, "nubimetrics_llamadas_por_hora")
    s = _con(monkeypatch, _limite(2, 0), _explorador())  # "Rate limit exceeded: 60/hour. Retry after 0s."
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 429
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 503
    assert _llamadas(s) == 1  # never retried
    assert db.query(Alerta).count() == 1
    estado = client.get(ESTADO, headers=auth_headers).json()
    assert estado["limite_aprendido"] == "60/hour"
    assert estado["llamadas_por_hora"] == 48  # 80 % of 60
    assert estado["activo"] is False and "limitó" in estado["motivo_apagado"]


def test_a_stated_limit_never_raises_the_hourly_cap(client, auth_headers, ver, config, db, monkeypatch):
    _con(monkeypatch, _limite(2, 0))  # 60/hour: 80 % is 48, above the default 15
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 429
    estado = client.get(ESTADO, headers=auth_headers).json()
    assert (estado["limite_aprendido"], estado["llamadas_por_hora"]) == ("60/hour", 15)


def test_switched_off_no_call_is_made_but_cached_answers_still_show(client, auth_headers, servidor, ver, config):
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    apagar = {"activo": False, "llamadas_por_dia": 100, "llamadas_por_hora": 15}
    assert client.put(ESTADO, headers=auth_headers, json=apagar).status_code == 200
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax"}).status_code == 503
    assert _llamadas(servidor) == 1

    r = client.put(ESTADO, headers=auth_headers, json={**apagar, "activo": True})
    assert r.json()["activo"] is True and r.json()["motivo_apagado"] is None
    assert client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax"}).status_code == 200


def test_admins_see_the_requests_per_day_and_set_the_budgets(client, auth_headers, servidor, ver, config, db):
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    ayer = (datetime.now(nubimetrics_estado.ARGENTINA) - timedelta(days=1)).date()
    db.add(NubimetricsCupo(periodo=f"d:{ayer:%Y-%m-%d}", usadas=5, fallidas=1))
    db.commit()

    r = client.put(ESTADO, headers=auth_headers, json={"activo": True, "llamadas_por_dia": 20, "llamadas_por_hora": 4})
    assert r.status_code == 200
    estado = r.json()
    assert (estado["llamadas_por_dia"], estado["llamadas_por_hora"]) == (20, 4)
    assert (estado["usadas_hoy"], estado["usadas_esta_hora"]) == (3, 3)
    assert estado["configurado"] is True and estado["limite_aprendido"] is None
    assert len(estado["uso"]) == 7
    assert (estado["uso"][0]["llamadas"], estado["uso"][0]["fallidas"]) == (3, 0)
    assert (estado["uso"][1]["llamadas"], estado["uso"][1]["fallidas"]) == (5, 1)


def test_the_switch_and_the_usage_need_nubimetrics_config(client, auth_headers, servidor, ver):
    assert client.get(ESTADO, headers=auth_headers).status_code == 403
    cambio = {"activo": False, "llamadas_por_dia": 5, "llamadas_por_hora": 1}
    assert client.put(ESTADO, headers=auth_headers, json=cambio).status_code == 403


@pytest.mark.parametrize("dia,hora", [(0, 15), (10001, 15), (100, 0), (100, 1001)])
def test_a_budget_out_of_range_is_refused(client, auth_headers, servidor, config, dia, hora):
    cambio = {"activo": True, "llamadas_por_dia": dia, "llamadas_por_hora": hora}
    assert client.put(ESTADO, headers=auth_headers, json=cambio).status_code == 422


@pytest.mark.parametrize("params", [{"titulo": "   "}, {"titulo": " x "}, {"titulo": "hex s", "categoria": "foo"}])
def test_blank_titles_and_bad_categories_are_refused(client, auth_headers, servidor, ver, params):
    assert client.get(MERCADO, headers=auth_headers, params=params).status_code == 422
    assert servidor.pedidos == []


@pytest.mark.parametrize(
    "respuesta",
    [
        _sse_de({"jsonrpc": "2.0", "id": 2, "error": {"message": "Traceback: KeyError 'units' in worker-7"}}),
        _sse_de(
            {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "B2B only"}], "isError": True}}
        ),
    ],
)
def test_a_failure_reads_as_a_plain_spanish_reason_never_nubimetrics_text(
    client, auth_headers, ver, monkeypatch, respuesta
):
    _con(monkeypatch, respuesta)
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.status_code == 502
    assert r.json()["error"]["message"] == FALLA


def test_refusals_that_turn_it_off_read_plainly_and_the_admins_keep_the_detail(
    client, auth_headers, ver, config, monkeypatch
):
    _con(monkeypatch, _sse("invalid_credentials.sse"))
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.json()["error"]["message"] == CREDENCIALES
    r = client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax"})
    assert r.status_code == 503 and "Invalid credentials" not in r.json()["error"]["message"]
    assert "se apagó solo" in r.json()["error"]["message"]
    assert "Invalid credentials" in client.get(ESTADO, headers=auth_headers).json()["motivo_apagado"]


def test_a_rate_limit_reads_plainly(client, auth_headers, ver, monkeypatch):
    _con(monkeypatch, _limite(2, 0))
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.status_code == 429 and r.json()["error"]["message"] == LIMITE


# ---------------------------------------------------------------- per-user cap (PR-MCP, owner L5)

# The cap is per Argentina hour: these tests run at a fixed instant, mid-hour, so they cannot cross an hour.
RELOJ = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)


class _Reloj(datetime):
    @classmethod
    def now(cls, tz=None):  # noqa: ANN001, ANN206 - mirrors datetime.now
        return RELOJ if tz is not None else RELOJ.replace(tzinfo=None)


@pytest.fixture()
def reloj(monkeypatch) -> datetime:
    """The market service's clock (cache, per-user cap, company budget) stopped at RELOJ."""
    monkeypatch.setattr(nubimetrics_mercado, "datetime", _Reloj)
    return RELOJ


def _otro_usuario(db, rol) -> dict:
    otro = Usuario(
        username="otro",
        email="otro@example.com",
        nombre="Otro",
        password_hash="x",
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(otro)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(data={'sub': otro.username})}"}


def test_each_user_has_an_hourly_cap_of_new_searches_cached_ones_are_free(
    client, auth_headers, servidor, ver, db, rol_ventas, reloj
):
    _cupo(db, 1, "nubimetrics_consultas_por_usuario_hora")
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    r = client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax"})
    assert r.status_code == 429
    assert r.json()["error"]["message"] == (
        "Llegaste a 1 búsquedas nuevas en Nubimetrics por usuario en esta hora; las búsquedas ya hechas siguen "
        "disponibles"
    )
    # A cached search costs nothing and is not capped.
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert _llamadas(servidor) == 1
    # The cap is per user: someone else still searches.
    assert client.get(MERCADO, headers=_otro_usuario(db, rol_ventas), params={"titulo": "hap ax"}).status_code == 200
    assert _llamadas(servidor) == 2


def test_a_search_refused_by_the_switch_does_not_spend_the_users_cap(
    client, auth_headers, servidor, ver, config, db, reloj
):
    _cupo(db, 1, "nubimetrics_consultas_por_usuario_hora")
    cambio = {"activo": False, "llamadas_por_dia": 100, "llamadas_por_hora": 15}
    assert client.put(ESTADO, headers=auth_headers, json=cambio).status_code == 200
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 503
    assert client.put(ESTADO, headers=auth_headers, json={**cambio, "activo": True}).status_code == 200
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200


def _busquedas_del_usuario(db, usuario) -> int:
    db.expire_all()
    fila = db.get(NubimetricsCupo, nubimetrics_estado.periodo_usuario(usuario.id, RELOJ))
    return fila.usadas if fila is not None else 0


def test_a_search_refused_by_the_companys_budget_does_not_spend_the_users_cap(
    client, auth_headers, servidor, ver, db, active_user, reloj
):
    _cupo(db, 2)  # a new search needs 3 requests: initialize, notification, call
    r = client.get(MERCADO, headers=auth_headers, params=HEX_S)
    assert r.status_code == 429 and "cupo diario" in r.json()["error"]["message"]
    assert _busquedas_del_usuario(db, active_user) == 0


def test_a_search_nubimetrics_fails_does_not_spend_the_users_cap(
    client, auth_headers, ver, db, active_user, monkeypatch, reloj
):
    _con(monkeypatch, _sse_de({"jsonrpc": "2.0", "id": 2, "error": {"message": "boom"}}))
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 502
    assert _busquedas_del_usuario(db, active_user) == 0


def test_an_answered_search_spends_one_of_the_users_cap(client, auth_headers, servidor, ver, db, active_user, reloj):
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200  # cached: free
    assert _busquedas_del_usuario(db, active_user) == 1


def test_the_per_user_cap_needs_nubimetrics_config(client, auth_headers, servidor, ver, db):
    _cupo(db, 7, "nubimetrics_consultas_por_usuario_hora")
    cambio = {"activo": True, "llamadas_por_dia": 100, "llamadas_por_hora": 15, "consultas_por_usuario_hora": 500}
    assert client.put(ESTADO, headers=auth_headers, json=cambio).status_code == 403
    db.expire_all()
    assert db.get(Configuracion, "nubimetrics_consultas_por_usuario_hora").valor == "7"


def test_the_per_user_cap_defaults_to_10_and_admins_set_it(client, auth_headers, servidor, config):
    assert client.get(ESTADO, headers=auth_headers).json()["consultas_por_usuario_hora"] == 10
    cambio = {"activo": True, "llamadas_por_dia": 100, "llamadas_por_hora": 15, "consultas_por_usuario_hora": 3}
    r = client.put(ESTADO, headers=auth_headers, json=cambio)
    assert r.status_code == 200 and r.json()["consultas_por_usuario_hora"] == 3
    # Left out, it keeps its value.
    del cambio["consultas_por_usuario_hora"]
    assert client.put(ESTADO, headers=auth_headers, json=cambio).json()["consultas_por_usuario_hora"] == 3


@pytest.mark.parametrize("valor", [0, 1001])
def test_a_per_user_cap_out_of_range_is_refused(client, auth_headers, servidor, config, valor):
    cambio = {"activo": True, "llamadas_por_dia": 100, "llamadas_por_hora": 15, "consultas_por_usuario_hora": valor}
    assert client.put(ESTADO, headers=auth_headers, json=cambio).status_code == 422
