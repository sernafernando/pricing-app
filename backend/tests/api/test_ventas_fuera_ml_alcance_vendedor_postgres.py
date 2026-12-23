"""metricas-vendedor-scope S2 on the old por fuera dashboard (/dashboard-ventas-fuera): "Each seller sees ONLY their
own metrics ... A user without the permission and without a linked seller sees nothing (empty state with an
explanation), never everything." Its rows (`ventas_fuera_ml_metricas`, the GBP sync) carry the seller's `sm_id`: without
`ventas_fuera.ver_todos_vendedores` every read keeps only the user's own (`usuarios.sm_id`), 403 without one.
Postgres world from `tests.services.test_sell_in_out_ventas_postgres`. Invented data only (the repo is public)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user
from app.api.endpoints import ventas_fuera_ml
from app.core.database import get_async_db, get_db
from tests.services import test_sell_in_out_ventas_postgres as w
from tests.services.sell_in import _world as w_in

pytestmark = pytest.mark.postgres

TODOS = "ventas_fuera.ver_todos_vendedores"
SIN_LINK = "Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)"
RANGO = {"from_date": "2026-11-01", "to_date": "2026-11-30"}


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("ventas_fuera_alcance") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


def _client(engine: Engine, sm_id, permisos=frozenset()) -> TestClient:
    app = FastAPI()
    app.include_router(ventas_fuera_ml.router, prefix="/api")
    factory = sessionmaker(bind=engine)

    def db() -> Iterator:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_async_db] = db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=7, es_superadmin=False, activo=True, sm_id=sm_id, _permisos_cache={"ventas_fuera.ver_dashboard", *permisos}
    )
    return TestClient(app)


def _seed(engine: Engine) -> dict:
    """One sale of seller 1 ("Vendedor Uno") and one of seller 2 ("Vendedor Dos"), each its own product."""
    refs = {}
    for sm_id, nombre, item in ((1, "Vendedor Uno", 2964), (2, "Vendedor Dos", 2965)):
        ref = w_in.venta(engine, "gbp", item, 2, w.DIA)
        w_in.update_venta(
            engine,
            "gbp",
            ref,
            sm_id=sm_id,
            vendedor=nombre,
            monto_total=1500,
            costo_total=1000,
            ganancia=500,
            markup_porcentaje=50,
        )
        refs[sm_id] = ref
    return refs


def _get(c: TestClient, path: str, **params):
    response = c.get(f"/api/ventas-fuera-ml{path}", params={**RANGO, **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_linked_seller_sees_only_their_own_sales_on_every_read(engine: Engine) -> None:
    refs = _seed(engine)
    c = _client(engine, 1)

    assert {op["id_operacion"] for op in _get(c, "/operaciones")} == {refs[1]}
    # Asking for another seller by name narrows within their own, never widens.
    assert _get(c, "/operaciones", vendedor="Vendedor Dos") == []
    assert _get(c, "/operaciones/count")["total"] == 1
    stats = _get(c, "/stats")
    assert set(stats["por_vendedor"]) == {"Vendedor Uno"} and stats["vendedores_disponibles"] == ["Vendedor Uno"]
    assert stats["total_ventas"] == 1
    assert [m["total_ventas"] for m in _get(c, "/por-marca")] == [1]
    assert [p["item_id"] for p in _get(c, "/top-productos")] == [2964]
    assert c.get(f"/api/ventas-fuera-ml/metricas/{_metrica_id(engine, refs[2])}").status_code == 404
    assert c.get(f"/api/ventas-fuera-ml/metricas/{_metrica_id(engine, refs[1])}").status_code == 200


def test_without_a_linked_seller_it_is_403_with_the_reason(engine: Engine) -> None:
    _seed(engine)
    for path in ("/operaciones", "/operaciones/count", "/stats", "/por-marca", "/top-productos"):
        response = _client(engine, None).get(f"/api/ventas-fuera-ml{path}", params=RANGO)
        assert response.status_code == 403, path
        assert SIN_LINK in response.text


def test_the_see_all_permission_sees_every_seller(engine: Engine) -> None:
    refs = _seed(engine)
    c = _client(engine, None, {TODOS})
    assert {op["id_operacion"] for op in _get(c, "/operaciones")} == set(refs.values())
    assert set(_get(c, "/stats")["por_vendedor"]) == {"Vendedor Uno", "Vendedor Dos"}


def _metrica_id(engine: Engine, ref: int) -> int:
    from sqlalchemy import text

    with engine.connect() as conn:
        return conn.execute(
            text("SELECT id FROM ventas_fuera_ml_metricas WHERE it_transaction = :r"), {"r": ref}
        ).scalar_one()


def test_a_seller_cannot_touch_another_sellers_sale(engine: Engine) -> None:
    """Writes follow the same scope: another seller's sale is 404, never edited (S2)."""
    refs = _seed(engine)
    c = _client(engine, 1, {"ventas.editar_costo", "ventas_fuera.ver_costo"})
    ajena = _metrica_id(engine, refs[2])

    assert c.patch(f"/api/ventas-fuera-ml/metricas/{ajena}", json={"marca": "X"}).status_code == 404
    assert c.put(f"/api/ventas-fuera-ml/metricas/{ajena}/costo", json={"costo_unitario": 1}).status_code == 404
    assert c.post("/api/ventas-fuera-ml/override", json={"it_transaction": refs[2], "marca": "X"}).status_code == 404
    assert c.delete(f"/api/ventas-fuera-ml/override/{refs[2]}").status_code == 404
    assert (
        c.patch(f"/api/ventas-fuera-ml/metricas/{_metrica_id(engine, refs[1])}", json={"marca": "X"}).status_code == 200
    )


GANANCIA, MARKUP, COSTO = "ventas_fuera.ver_ganancia", "ventas_fuera.ver_markup", "ventas_fuera.ver_costo"


def test_each_figure_needs_its_own_permission(engine: Engine) -> None:
    """S3 on this screen too: cost, ganancia $ and markup % each by its own permission (owner L3: "el problema es
    diferenciar ganancia con mark up")."""
    refs = _seed(engine)
    solo_ganancia = _client(engine, None, {TODOS, GANANCIA})
    solo_markup = _client(engine, None, {TODOS, MARKUP})

    op = {o["id_operacion"]: o for o in _get(solo_ganancia, "/operaciones")}[refs[1]]
    assert (op["costo_pesos_sin_iva"], op["markup"]) == (None, None) and op["ganancia"] == 500
    stats = _get(solo_ganancia, "/stats")
    assert (stats["costo_total"], stats["markup_promedio"]) == (None, None) and stats["ganancia_total"] == 1000
    marca = _get(solo_ganancia, "/por-marca")[0]
    assert (marca["costo_total"], marca["markup_promedio"]) == (None, None) and float(marca["ganancia"]) == 1000

    op = {o["id_operacion"]: o for o in _get(solo_markup, "/operaciones")}[refs[1]]
    assert (op["costo_pesos_sin_iva"], op["ganancia"]) == (None, None) and op["markup"] is not None
    stats = _get(solo_markup, "/stats")
    assert (stats["costo_total"], stats["ganancia_total"]) == (None, None) and stats["markup_promedio"] is not None
    detalle = solo_markup.get(f"/api/ventas-fuera-ml/metricas/{_metrica_id(engine, refs[1])}").json()
    assert (detalle["costo_unitario"], detalle["ganancia"]) == (None, None)


def test_setting_a_cost_needs_seeing_it(engine: Engine) -> None:
    refs = _seed(engine)
    c = _client(engine, None, {TODOS, "ventas.editar_costo"})
    response = c.put(f"/api/ventas-fuera-ml/metricas/{_metrica_id(engine, refs[1])}/costo", json={"costo_unitario": 1})
    assert response.status_code == 403 and COSTO in response.text
