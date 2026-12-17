"""The old ML dashboard's Postgres-only reads through HTTP (metricas-vendedor-scope, 09/12): with its screen and its cost
permission `/dashboard-ml/por-dia`, `/ventas-ml/operaciones-con-metricas` and `/ventas-ml/exportar-operaciones` answer
200 with the sale; a seller with VENTAS's prod permissions and every brand gets 403. `/buscar-productos-erp` (ILIKE)
returns the product's cost only to the screens that read it (`COSTO_ERP`). The SQLite side of these gates is
`tests/api/test_ventas_ml_legacy_permisos.py`. Invented data only."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user
from app.api.endpoints import dashboard_ml, ventas_ml, ventas_tienda_nube
from app.api.endpoints.offsets_ganancia import _utilidades
from app.core.database import get_async_db, get_db
from app.scripts import agregar_metricas_ml_incremental as incremental
from app.models.metodo_pago_tn import MetodoPagoTN
from app.models.venta_override import VentaTiendaNubeOverride
from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
from tests.api.test_ventas_ml_legacy_permisos import VENTAS_PROD
from tests.services.metricas_ml_legacy import _world as w

pytestmark = pytest.mark.postgres

A = 6201
DESDE, HASTA = datetime(2026, 9, 1), datetime(2026, 10, 31, 23, 59, 59)
DASHBOARD = ("ventas_ml.ver_dashboard", "ventas_ml.ver_rentabilidad", "ventas_ml.ver_todas_marcas")
LECTURAS = [
    ("/api/dashboard-ml/por-dia", {"fecha_desde": "2026-10-01", "fecha_hasta": "2026-10-31"}),
    ("/api/ventas-ml/operaciones-con-metricas", {"from_date": "2026-10-01", "to_date": "2026-10-31"}),
    ("/api/ventas-ml/exportar-operaciones", {"from_date": "2026-10-01", "to_date": "2026-10-31"}),
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("metricas_ml_http") as engine:
        # What Tienda Nube's operations join besides the metrics (throwaway schema: dropped with it).
        VentaTiendaNubeOverride.__table__.create(engine, checkfirst=True)
        MetodoPagoTN.__table__.create(engine, checkfirst=True)
        w.run(engine, "CREATE TABLE IF NOT EXISTS tb_customer (comp_id INTEGER, cust_id INTEGER, cust_name TEXT)")
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    # Before the world's own tables: they reference `usuarios`.
    w.run(engine, "DELETE FROM ventas_tienda_nube_override")
    w.run(engine, "DELETE FROM metodos_pago_tienda_nube")
    w.clean(engine)


def _client(engine: Engine, permisos) -> TestClient:
    app = FastAPI()
    for router in (dashboard_ml.router, ventas_ml.router, ventas_tienda_nube.router, _utilidades.router):
        app.include_router(router, prefix="/api")
    factory = sessionmaker(bind=engine)

    def db() -> Iterator:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_async_db] = db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=7, es_superadmin=False, activo=True, rol_codigo="VENTAS", sm_id=None, _permisos_cache=set(permisos)
    )
    return TestClient(app)


def _una_venta(engine: Engine) -> None:
    """Product A (USD list cost 30, rate 1000) sold once on 10-05, aggregated by the metrics cron."""
    w.producto(engine, A, costo="30")
    w.costo_lista(engine, A, datetime(2026, 9, 1, 9), "30")
    w.tipo_cambio(engine, datetime(2026, 9, 1).date(), 1000)
    w.venta_ml(engine, A, datetime(2026, 10, 5, 15))
    with sessionmaker(bind=engine)() as session:
        incremental.process_and_insert(session, incremental.calcular_metricas_locales(session, DESDE, HASTA))
        session.commit()


@pytest.mark.parametrize(("path", "params"), LECTURAS, ids=[path for path, _ in LECTURAS])
def test_the_cost_reads_answer_with_the_screen_and_the_cost_permission(engine: Engine, path, params) -> None:
    _una_venta(engine)

    resp = _client(engine, DASHBOARD).get(path, params=params)

    assert resp.status_code == 200, resp.text
    if path.endswith("exportar-operaciones"):
        assert resp.headers["content-type"].startswith("application/vnd.openxmlformats")
    else:
        assert len(resp.json()) == 1


@pytest.mark.parametrize(("path", "params"), LECTURAS, ids=[path for path, _ in LECTURAS])
@pytest.mark.parametrize("con_seed", [False, True], ids=["prod-grants", "prod-grants+repo-seed-ver_dashboard"])
def test_a_seller_with_every_brand_gets_403(engine: Engine, path, params, con_seed) -> None:
    _una_venta(engine)
    permisos = set(VENTAS_PROD) | ({"ventas_ml.ver_dashboard"} if con_seed else set())

    resp = _client(engine, permisos).get(path, params=params)

    assert resp.status_code == 403, resp.text


def test_buscar_productos_erp_without_a_cost_permission_hides_the_cost(engine: Engine) -> None:
    """A screen that only looks products up (Publicaciones ML's Vincular producto) finds them; their cost stays hidden.
    The search itself asks for one of its screens (`PERMISOS_BUSCAR_PRODUCTOS_ERP`, #2742 sweep)."""
    w.producto(engine, A, costo="30")

    resp = _client(engine, {"ml_publicaciones.vincular"}).get("/api/buscar-productos-erp", params={"q": f"C{A}"})

    assert resp.status_code == 200, resp.text
    assert [(p["item_id"], p["costo_unitario"], p["moneda_costo"]) for p in resp.json()] == [(A, None, None)]


@pytest.mark.parametrize("codigo", _utilidades.COSTO_ERP)
def test_buscar_productos_erp_keeps_the_cost_for_the_screens_that_read_it(engine: Engine, codigo: str) -> None:
    """The cost permission, the cost editor (Dashboard and Operaciones por fuera), the Tienda markups setup and the
    manual remito of Envíos Flex (its unit price) read it."""
    w.producto(engine, A, costo="30")

    # Plus a screen that calls the search (#2742 sweep); `ventas_fuera.ver_dashboard` shows no cost by itself.
    resp = _client(engine, {codigo, "ventas_fuera.ver_dashboard"}).get(
        "/api/buscar-productos-erp", params={"q": f"C{A}"}
    )

    assert [(p["costo_unitario"], p["moneda_costo"]) for p in resp.json()] == [(30.0, "USD")]


# ── Tienda Nube's dashboard (`/ventas-tienda-nube/*`): its screen's permission; cost only with ver_ganancia ──

TN_DASHBOARD, TN_GANANCIA = "ventas_tn.ver_dashboard", "ventas_tn.ver_ganancia"
TN_EDITAR = "ventas_tn.editar_overrides"
JUNIO = {"from_date": "2026-06-01", "to_date": "2026-06-30"}
COSTO_TN_OPERACION = ("costo_unitario", "costo_pesos_sin_iva", "ganancia", "markup")
COSTO_TN_STATS = ("costo_total", "ganancia_total", "markup_promedio")


def _venta_tn(engine: Engine) -> None:
    """One Tienda Nube sale of 1000 at cost 600 in June 2026."""
    with sessionmaker(bind=engine)() as session:
        session.add(
            VentaTiendaNubeMetrica(
                it_transaction=990001,
                item_id=990001,
                codigo="TN-990001",
                descripcion="Producto TN",
                marca="MarcaEj",
                categoria="CategoriaEj",
                fecha_venta=datetime(2026, 6, 15, 12),
                sd_id=1,
                signo=1,
                cantidad=1,
                monto_unitario=1000.0,
                monto_total=1000.0,
                costo_unitario=600.0,
                costo_total=600.0,
                moneda_costo="ARS",
                comision_porcentaje=0.0,
                comision_monto=0.0,
                ganancia=300.0,
                markup_porcentaje=50.0,
            )
        )
        session.commit()


@pytest.mark.parametrize("path", ["/api/ventas-tienda-nube/stats", "/api/ventas-tienda-nube/operaciones"])
def test_tn_sales_without_its_screen_permission_are_403(engine: Engine, path: str) -> None:
    resp = _client(engine, VENTAS_PROD).get(path, params=JUNIO)

    assert resp.status_code == 403, resp.text
    assert TN_DASHBOARD in resp.text


def test_tn_sales_blank_their_cost_without_ver_ganancia(engine: Engine) -> None:
    """MARKETING opens the dashboard without `ventas_tn.ver_ganancia`: its sales, never their cost."""
    _venta_tn(engine)
    c = _client(engine, {TN_DASHBOARD})

    stats = c.get("/api/ventas-tienda-nube/stats", params=JUNIO).json()
    (op,) = c.get("/api/ventas-tienda-nube/operaciones", params=JUNIO).json()

    assert {k: stats[k] for k in COSTO_TN_STATS} == dict.fromkeys(COSTO_TN_STATS)
    assert stats["total_ventas"] == 1
    assert {k: op[k] for k in COSTO_TN_OPERACION} == dict.fromkeys(COSTO_TN_OPERACION)
    assert op["precio_final_sin_iva"] == 1000.0


def test_tn_sales_keep_their_cost_with_ver_ganancia(engine: Engine) -> None:
    _venta_tn(engine)
    c = _client(engine, {TN_DASHBOARD, TN_GANANCIA})

    stats = c.get("/api/ventas-tienda-nube/stats", params=JUNIO).json()
    (op,) = c.get("/api/ventas-tienda-nube/operaciones", params=JUNIO).json()

    assert float(stats["costo_total"]) == 600.0
    assert op["costo_unitario"] == 600.0 and op["ganancia"] is not None


def test_tn_overrides_blank_the_manual_cost_without_ver_ganancia(engine: Engine) -> None:
    """The overrides carry the manual cost: blank without the permission, the rest of the override stays."""
    _venta_tn(engine)
    w.run(
        engine,
        "INSERT INTO ventas_tienda_nube_override (it_transaction, marca, costo_unitario) VALUES (990001, 'Otra', 650)",
    )

    sin = _client(engine, {TN_DASHBOARD}).get("/api/ventas-tienda-nube/overrides", params=JUNIO).json()
    con = _client(engine, {TN_DASHBOARD, TN_GANANCIA}).get("/api/ventas-tienda-nube/overrides", params=JUNIO).json()

    assert (sin["990001"]["marca"], sin["990001"]["costo_unitario"]) == ("Otra", None)
    assert con["990001"]["costo_unitario"] == 650.0


def test_tn_editing_a_sale_answers_without_its_cost_without_ver_ganancia(engine: Engine) -> None:
    """Editing the brand (no cost permission needed) must not hand back the sale's cost, ganancia or markup."""
    _venta_tn(engine)
    (metrica_id,) = w.rows(engine, "SELECT id FROM ventas_tienda_nube_metricas WHERE it_transaction = 990001")[0]

    resp = _client(engine, {TN_DASHBOARD, TN_EDITAR}).patch(
        f"/api/ventas-tienda-nube/metricas/{metrica_id}", json={"marca": "Otra", "motivo": "Marca mal cargada"}
    )

    assert resp.status_code == 200, resp.text
    metrica = resp.json()["metrica"]
    costo = {k: v for k, v in metrica.items() if k in ventas_tienda_nube.COSTO_TN}
    assert metrica["marca"] == "Otra"
    assert costo and set(costo.values()) == {None}, metrica


@pytest.mark.parametrize(
    "path",
    [
        "/api/ventas-tienda-nube/por-marca",
        "/api/ventas-tienda-nube/por-categoria",
    ],
)
def test_tn_aggregates_blank_their_cost_without_ver_ganancia(engine: Engine, path: str) -> None:
    _venta_tn(engine)

    sin = _client(engine, {TN_DASHBOARD}).get(path, params=JUNIO)
    con = _client(engine, {TN_DASHBOARD, TN_GANANCIA}).get(path, params=JUNIO).json()

    assert sin.status_code == 200, sin.text
    (fila,) = sin.json()
    costo = {k: v for k, v in fila.items() if k in ventas_tienda_nube.COSTO_TN}
    assert costo and set(costo.values()) == {None}, fila
    (con_fila,) = con
    assert {k: v for k, v in con_fila.items() if k in ventas_tienda_nube.COSTO_TN and v is not None}, con_fila


# Its writes (the overrides, the payment method, a sale's brand/category): `ventas_tn.editar_overrides`; a cost
# alone keeps asking `ventas.editar_costo` only (tests/routers/test_ventas_costo_permiso_postgres.py).
def _escrituras(metrica_id: int) -> list:
    return [
        ("patch", f"/api/ventas-tienda-nube/metricas/{metrica_id}", {"json": {"marca": "Otra"}}),
        ("post", "/api/ventas-tienda-nube/override", {"json": {"it_transaction": 990001, "marca": "Otra"}}),
        ("delete", "/api/ventas-tienda-nube/override/990001", {}),
        ("post", "/api/ventas-tienda-nube/metodo-pago", {"json": {"it_transaction": 990001, "metodo_pago": "tarjeta"}}),
        (
            "post",
            "/api/ventas-tienda-nube/metodos-pago/bulk",
            {"json": {"operaciones": [{"it_transaction": 990001, "metodo_pago": "tarjeta"}]}},
        ),
    ]


ESCRITURAS = ["patch-metrica", "post-override", "delete-override", "post-metodo-pago", "post-metodos-pago-bulk"]


def _con_override(engine: Engine) -> int:
    """The June sale with a brand override, and the user 7 the writes record as their author."""
    _venta_tn(engine)
    w.run(engine, "INSERT INTO usuarios (id, nombre, activo) VALUES (7, 'Usuaria Ejemplo', true)")
    w.run(engine, "INSERT INTO ventas_tienda_nube_override (it_transaction, marca) VALUES (990001, 'Previa')")
    return w.rows(engine, "SELECT id FROM ventas_tienda_nube_metricas WHERE it_transaction = 990001")[0][0]


@pytest.mark.parametrize("i", range(5), ids=ESCRITURAS)
def test_tn_writes_without_editar_overrides_are_403(engine: Engine, i: int) -> None:
    metodo, path, kwargs = _escrituras(_con_override(engine))[i]

    resp = getattr(_client(engine, {TN_DASHBOARD, TN_GANANCIA}), metodo)(path, **kwargs)

    assert resp.status_code == 403, resp.text
    assert TN_EDITAR in resp.text


@pytest.mark.parametrize("i", range(5), ids=ESCRITURAS)
def test_tn_writes_with_editar_overrides_pass(engine: Engine, i: int) -> None:
    metodo, path, kwargs = _escrituras(_con_override(engine))[i]

    resp = getattr(_client(engine, {TN_DASHBOARD, TN_EDITAR}), metodo)(path, **kwargs)

    assert resp.status_code == 200, resp.text


def test_tn_live_listing_blanks_its_cost_and_leaks_no_extra_column(engine: Engine, monkeypatch) -> None:
    """GET /ventas-tienda-nube (GBP live: its query stubbed, its rows as `filas_listado` hands them): without
    ver_ganancia the cost, ganancia and markup are blank, and the blanked answer still goes through the response
    model, so a column the model drops never leaks."""
    fila = {
        **dict.fromkeys(ventas_tienda_nube.VentaTiendaNubeResponse.model_fields),
        "id_operacion": 1,
        "metrica_id": None,
        "sucursal": "Sucursal Ejemplo",
        "cliente": "Cliente Ejemplo",
        "fecha": datetime(2026, 6, 15, 12),
        "precio_final_sin_iva": 1000,
        "costo_pesos_sin_iva": 600,
        "markup": 0.65,
        "columna_interna": "no sale",
    }
    monkeypatch.setattr(ventas_tienda_nube, "get_ventas_tienda_nube_query", lambda: "SELECT 1")
    monkeypatch.setattr(ventas_tienda_nube, "filas_listado", lambda *_a: [dict(fila)])

    (sin,) = _client(engine, {TN_DASHBOARD}).get("/api/ventas-tienda-nube", params=JUNIO).json()
    (con,) = _client(engine, {TN_DASHBOARD, TN_GANANCIA}).get("/api/ventas-tienda-nube", params=JUNIO).json()

    assert (sin["costo_pesos_sin_iva"], sin["ganancia"], sin["markup"]) == (None, None, None)
    assert float(sin["precio_final_sin_iva"]) == 1000.0
    assert "columna_interna" not in sin and "columna_interna" not in con
    assert float(con["costo_pesos_sin_iva"]) == 600.0 and con["ganancia"] is not None


def test_tn_an_empty_override_is_not_a_cost_and_needs_editar_overrides(engine: Engine) -> None:
    """Only a manual cost ALONE skips `ventas_tn.editar_overrides`: a request with nothing set still writes a row."""
    _con_override(engine)

    resp = _client(engine, {TN_DASHBOARD, "ventas.editar_costo"}).post(
        "/api/ventas-tienda-nube/override", json={"it_transaction": 990001}
    )

    assert resp.status_code == 403, resp.text
    assert TN_EDITAR in resp.text
