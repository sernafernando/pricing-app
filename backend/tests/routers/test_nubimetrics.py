"""`GET /api/nubimetrics/mercado` (handoffs/nubimetrics-plan.md PR1, owner L3 (a)): market rotation of a product, for
users with `nubimetrics.ver`, served from a DB cache so the same search never costs the company's quota twice.

The server is mocked at the HTTP layer with the answer it gave on 09/12 for "hex s" + MIKROTIK (captured, trimmed to
8 listings, window 2026-11-01..2026-12-08 = 38 days).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.config import settings
from app.models.nubimetrics import NubimetricsCache, NubimetricsLlamada
from app.services import nubimetrics_cliente as nc
from tests._nubimetrics_servidor import Servidor, _sse

MERCADO = "/api/nubimetrics/mercado"
HEX_S = {"titulo": "hex s", "marca": "MIKROTIK"}


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(nc, "_dormir", lambda _s: None)
    nc.reiniciar_estado()


@pytest.fixture()
def servidor(monkeypatch):
    s = Servidor(*[_sse("explorer_hex_s.sse")] * 5)
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(s))
    monkeypatch.setattr(nc, "_dormir", lambda _s: None)
    nc.reiniciar_estado()
    return s


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "nubimetrics.ver")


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


def test_the_daily_budget_is_kept_new_searches_wait_cached_ones_still_answer(
    client, auth_headers, servidor, ver, monkeypatch
):
    monkeypatch.setattr(settings, "NUBIMETRICS_LLAMADAS_POR_DIA", 1)
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    r = client.get(MERCADO, headers=auth_headers, params={"titulo": "hap ax", "marca": "MIKROTIK"})
    assert r.status_code == 429
    assert "cupo" in r.json()["error"]["message"]
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    assert _llamadas(servidor) == 1


def test_the_budget_counts_every_call_refreshes_and_failures_included(
    client, auth_headers, servidor, ver, db, monkeypatch
):
    monkeypatch.setattr(settings, "NUBIMETRICS_LLAMADAS_POR_DIA", 2)
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 200
    fila = db.query(NubimetricsCache).one()
    fila.obtenido_en = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    assert client.get(MERCADO, headers=auth_headers, params={**HEX_S, "actualizar": True}).status_code == 200
    fila = db.query(NubimetricsCache).one()
    fila.obtenido_en = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    # Same row refreshed twice: two calls, so the budget of 2 is used up.
    assert client.get(MERCADO, headers=auth_headers, params={**HEX_S, "actualizar": True}).status_code == 429
    assert _llamadas(servidor) == 2
    assert db.query(NubimetricsLlamada).count() == 2


def test_a_failed_call_counts_too(client, auth_headers, ver, db, monkeypatch):
    s = Servidor(_sse("invalid_credentials.sse"))
    monkeypatch.setattr(settings, "NUBIMETRICS_API_KEY", "test-key")
    monkeypatch.setattr(nc, "TRANSPORTE", httpx.MockTransport(s))
    nc.reiniciar_estado()
    assert client.get(MERCADO, headers=auth_headers, params=HEX_S).status_code == 502
    assert db.query(NubimetricsLlamada).count() == 1
    assert db.query(NubimetricsCache).count() == 0


def test_no_database_transaction_is_held_while_nubimetrics_answers(client, auth_headers, ver, db, monkeypatch):
    abiertas = []
    s = Servidor(_sse("explorer_hex_s.sse"), al_llamar=lambda: abiertas.append(db.in_transaction()))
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
