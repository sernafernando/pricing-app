"""`costos_tp` ("Costos TP" of Publicaciones ML) on the promotion reads: who may ask it, and that each route prices
over the tick it was given. What the tick does to a markup is pinned in `test_promo_markup_header_postgres.py`."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import costos_tp as ask
from app.api.deps import get_current_user
from app.core.database import get_db
from app.main import app
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.usuario import Usuario
from app.routers import ml_promotions
from app.services import ml_promotions_pricing
from app.services.ml_publications.view.costo_tp import CostosTp

ROUTES = [
    ("GET", "/api/promociones/item/MLA1", {}),
    ("GET", "/api/promociones/item/MLA1/markup", {"price": 1000}),
    ("GET", "/api/promociones/catalogo-competencia/MLA1", {}),
    ("POST", "/api/promociones/catalogo-competencia/MLA1/refresh", {}),
]
by_route = pytest.mark.parametrize(
    ("method", "path", "params"), ROUTES, ids=["promos", "price", "competition", "refresh"]
)


TP_STORES = (471846, 2645)  # today's and the one it had: Mercado Libre renumbered it


@pytest.fixture()
def denied() -> set[str]:
    return set()


@pytest.fixture()
def client(db, denied, monkeypatch):
    permisos = SimpleNamespace(tiene_permiso=lambda user, codigo: codigo not in denied)
    monkeypatch.setattr(ask, "PermisosService", lambda _db: permisos)
    monkeypatch.setattr(ml_promotions, "PermisosService", lambda _db: permisos)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: Usuario(id=1, username="tester")
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def priced(monkeypatch) -> list:
    """The tick each pricing of a request got; no Mercado Libre nor mirror behind the routes."""
    seen: list = []

    def contexto(db, mla, *, tp=None):
        seen.append(tp)
        return None

    async def no_rows(db, mlas):
        return []

    def competencia(db, mla, row, tp=None):
        seen.append(tp)
        return ml_promotions.CatalogCompetitionSnapshot(mla=mla, fetch_status="never")

    monkeypatch.setattr(ml_promotions, "resolver_contexto_promos", contexto)
    monkeypatch.setattr(ml_promotions, "fetch_item_promotions", lambda mla, active_only: [])
    monkeypatch.setattr(ml_promotions, "refrescar_competencia_catalogo", no_rows)
    monkeypatch.setattr(ml_promotions, "_competencia_response", competencia)
    return seen


@pytest.fixture()
def tp_store(db) -> None:
    for order, store in enumerate(TP_STORES, start=1):
        db.add(MlTiendaOficial(store_id=store, nombre="TP-Link", clave="tplink", orden=order, activa=True))
    db.flush()


@by_route
def test_the_route_prices_over_the_tick(client, tp_store, priced, method, path, params) -> None:
    response = client.request(method, path, params={**params, "costos_tp": "true"})
    assert response.status_code == 200, response.text
    assert priced == [CostosTp(frozenset(TP_STORES))]


@by_route
def test_without_the_tick_no_costo_tp_is_asked(client, tp_store, priced, method, path, params) -> None:
    assert client.request(method, path, params=params).status_code == 200
    assert not any(priced)


@by_route
def test_the_tick_needs_ver_ganancia(client, tp_store, priced, denied, method, path, params) -> None:
    denied.add("ml_metricas.ver_ganancia")
    assert client.request(method, path, params={**params, "costos_tp": "true"}).status_code == 403
    assert priced == []


@by_route
def test_no_tp_store_configured_is_an_error(client, priced, method, path, params) -> None:
    assert client.request(method, path, params={**params, "costos_tp": "true"}).status_code == 503
    assert priced == []


BODY = {"promotion_id": "P1", "promotion_type": "SMART", "precio_visto": 1000, "markup_visto": 12.5}


@pytest.fixture()
def enrolled(monkeypatch) -> dict:
    """An enroll ML answers at another price; what was sent, and what each markup was computed over."""
    seen: dict = {"sent": [], "over": []}
    result = {
        "submitted": True,
        "status": "submitted",
        "precio_difiere": True,
        "precio_aplicado": 900.0,
        "live_promo": {"price": 900},
    }

    def enroll(mla, *args, **kwargs):
        seen["sent"].append((mla, args, kwargs))
        return {**result, **seen.get("result", {})}

    def markup(db, mla, promotion_type, live, price=None, tp=None):
        seen["over"].append(tp)
        return -3.0 if tp else 5.0

    monkeypatch.setattr(ml_promotions, "enroll_one_item", enroll)
    monkeypatch.setattr(ml_promotions, "markup_de_oferta_live", markup)
    monkeypatch.setattr(ml_promotions, "_raise_if_write_rejected", lambda outcome: None)
    return seen


def enroll(client, **params):
    return client.post("/api/promociones/item/MLA1", json=BODY, params=params)


def test_an_enroll_answers_its_markup_over_the_tick_and_sends_the_same(client, tp_store, enrolled) -> None:
    con, sin = enroll(client, costos_tp="true"), enroll(client)
    assert (con.status_code, sin.status_code) == (200, 200), con.text
    assert (con.json()["markup_aplicado"], sin.json()["markup_aplicado"]) == (-3.0, 5.0)
    assert enrolled["over"] == [CostosTp(frozenset(TP_STORES)), None]
    assert enrolled["sent"][0] == enrolled["sent"][1]


def test_a_changed_price_is_answered_over_the_tick(client, tp_store, enrolled) -> None:
    enrolled["result"] = {"status": "rejected_price_changed", "precio_actual": 900.0}
    con = enroll(client, costos_tp="true")
    assert (con.status_code, con.json()["markup_actual"]) == (409, -3.0)
    assert enroll(client).json()["markup_actual"] == 5.0


def test_an_enroll_over_the_tick_without_ver_ganancia_sends_nothing(client, tp_store, enrolled, denied) -> None:
    denied.add("ml_metricas.ver_ganancia")
    assert enroll(client, costos_tp="true").status_code == 403
    assert enrolled["sent"] == []


def test_the_live_offer_is_priced_with_the_context_of_the_tick(db, monkeypatch) -> None:
    tp, seen = CostosTp(frozenset(TP_STORES)), []
    monkeypatch.setattr(ml_promotions_pricing, "resolver_contexto_promos", lambda db, mla, *, tp=None: ("over", tp))
    monkeypatch.setattr(
        ml_promotions_pricing, "enriquecer_markup_por_promo", lambda db, mla, promos, **kw: seen.append(kw)
    )
    ml_promotions_pricing.markup_de_oferta_live(db, "MLA1", "SMART", {"price": 900}, tp=tp)
    ml_promotions_pricing.markup_de_oferta_live(db, "MLA1", "SMART", {"price": 900})
    assert seen == [{"context": ("over", tp)}, {}]
