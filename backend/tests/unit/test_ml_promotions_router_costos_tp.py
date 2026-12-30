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
