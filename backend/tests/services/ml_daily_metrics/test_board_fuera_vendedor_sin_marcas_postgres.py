"""metricas-fuera-sin-scope-marcas, end to end (owner 09/12: "los vendedores no debería necesitar el permiso de marca
para ver métricas por fuera"): a real seller (VENTAS role, linked to their GBP seller by `usuarios.sm_id`, without
`ventas_fuera.ver_todos_vendedores`, without any PM brand and without `ventas_ml.ver_todas_marcas`) through the HTTP
API with the REAL brand scope (`pm_scope`, not stubbed): por fuera shows their own documents and no other seller's,
Todo adds no ML sale (they have no brand), the Clientes calls and recordings answer only for their own customers, and
the sell out remainder of por fuera and Todo is never narrowed by brand. Every name, customer and amount here is
INVENTED."""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.api.deps import get_current_user
from app.models.marca_pm import MarcaPM
from app.models.marca_sub_pm import MarcaSubPM
from app.routers import ml_metricas
from app.services.anura import reproduccion
from app.services.ml_daily_metrics import board
from app.services.sell_out.resumen import Remanente
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    MONITOR,
    URL,
    _client,
    _env,
    _get,
    _ml_sale,
    conn,
    db,
    fuera_engine,
)
from tests.services.ml_daily_metrics.test_board_fuera_clientes_postgres import mirror_tables  # noqa: F401 -- fixture
from tests.services.ml_daily_metrics.test_board_fuera_vendedores_postgres import _seed

pytestmark = pytest.mark.postgres

# The brand scope as the app resolves it, captured before `_env` stubs it with the full view.
SCOPE_REAL = ml_metricas._scope_pairs

# The VENTAS role's Métricas permissions in prod on 09/12, without "see every seller" (own seller only), plus
# listening to recordings (ADMIN only by seed: granted here so the scope, not the permission, decides).
VENDEDOR = {
    "ml_metricas.ver",
    "ml_metricas.ver_ganancia",
    "ventas_fuera.ver_costo",
    "ventas_fuera.ver_markup",
    "ventas_fuera.ver_metricas_pdf",
    "ventas_fuera.ver_operaciones",
    "clientes.escuchar_llamadas",
}
PROPIO, AJENO = "c:100", "c:200"  # Vendedor Uno sold to customer 100 only; customer 200 is Vendedor Dos's.


@pytest.fixture()
def vendedor_uno(conn, db, monkeypatch):
    """Vendedor Uno's client: user 7 (VENTAS, `sm_id` 1), no PM brand of its own (MarcaUno belongs to user 8)."""
    monkeypatch.setattr(ml_metricas, "_scope_pairs", SCOPE_REAL)
    for table in (MarcaPM.__table__, MarcaSubPM.__table__):
        table.create(conn, checkfirst=True)
    conn.execute(text("INSERT INTO usuarios (id) VALUES (7), (8) ON CONFLICT DO NOTHING"))
    conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES ('MarcaUno', 'Cat', 8)"))
    for sm_id, nombre in ((1, "Vendedor Uno Ejemplo"), (2, "Vendedor Dos Ejemplo")):
        conn.execute(
            text("INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, :id, :n)"), {"id": sm_id, "n": nombre}
        )
    _seed(db)
    _ml_sale(db, MONITOR, "MLA9001", date(2026, 9, 5), gross="200")
    c = _client(conn, monkeypatch, VENDEDOR)
    c.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=7, es_superadmin=False, activo=True, rol_codigo="VENTAS", sm_id=1, _permisos_cache=set(VENDEDOR)
    )
    return c


def _units_gross(body: dict) -> tuple:
    return body["kpis"]["units"]["value"], body["kpis"]["gross"]["value"]


class TestVendedorSinMarcas:
    def test_the_brand_scope_is_real_and_empty(self, vendedor_uno, db) -> None:
        assert SCOPE_REAL(db, vendedor_uno.app.dependency_overrides[get_current_user]()) == []

    def test_fuera_shows_only_their_own_documents(self, vendedor_uno) -> None:
        body = _get(vendedor_uno, canal="fuera")

        # Their monitor (1210) and two books (4420): Vendedor Dos's monitor and book never count.
        assert _units_gross(body) == (3, 5630.0)
        assert {row["title"] for row in body["rows"]} == {"Monitor Ejemplo 24", "Libro Ejemplo"}
        assert body["facets"]["vendedores"] == ["Vendedor Uno Ejemplo"]  # the GBP name (incident 11/12 A4)

    def test_todo_is_their_fuera_sales_and_no_ml_sale(self, vendedor_uno) -> None:
        body = _get(vendedor_uno, canal="todo")

        assert _units_gross(body) == (3, 5630.0)
        ml = body["kpis"]["gross"]["series_por_canal"]["ml"]
        assert ml == [0.0] * len(ml)

    def test_ml_shows_nothing_without_brands(self, vendedor_uno) -> None:
        body = _get(vendedor_uno, canal="ml")

        assert body["rows"] == [] and _units_gross(body) == (0, 0.0)


class TestLlamadasDelVendedor:
    """The calls and recordings of the Clientes view answer for their own customers only (S2), never by brand."""

    @pytest.fixture(autouse=True)
    def _una_llamada(self, monkeypatch):
        llamada = SimpleNamespace(
            anura_id=55,
            fecha=datetime(2026, 9, 20, tzinfo=timezone.utc),
            entrante=True,
            atendida=True,
            duracion_seg=30,
            quien="Interno Ejemplo",
            grabada=True,
            suelta=False,
        )
        datos = SimpleNamespace(
            llamadas=[llamada], ultimo_contacto=None, ultimo_contacto_canal=None, dias_sin_contacto=None
        )
        monkeypatch.setattr(ml_metricas.contacto_cliente, "contacto", lambda *_a, **_k: datos)
        monkeypatch.setattr(ml_metricas.contacto_cliente, "llamada_grabada", lambda *_a: True)
        # Past the scope the recording asks Anura: unconfigured here, so reaching it answers 503.
        monkeypatch.setattr(reproduccion.acceso, "configurado", lambda: False)

    def test_their_customer_gets_its_calls_and_another_sellers_none(self, vendedor_uno) -> None:
        propio = _get(vendedor_uno, f"{URL}/clientes/llamadas", canal="fuera", cliente=PROPIO)
        ajeno = _get(vendedor_uno, f"{URL}/clientes/llamadas", canal="fuera", cliente=AJENO)

        assert [c["anura_id"] for c in propio["llamadas"]] == [55]
        assert ajeno["llamadas"] == []

    def test_another_sellers_customer_recording_is_404(self, vendedor_uno) -> None:
        ajeno = vendedor_uno.get(f"{URL}/clientes/llamadas/55/grabacion", params={"canal": "fuera", "cliente": AJENO})
        propio = vendedor_uno.get(f"{URL}/clientes/llamadas/55/grabacion", params={"canal": "fuera", "cliente": PROPIO})

        assert ajeno.status_code == 404, ajeno.text
        assert propio.status_code == 503, propio.text


class TestRemanenteSinMarcas:
    """The sell out remainder (`Board.remanente`) of por fuera and Todo is not narrowed by brand: a seller without
    brands sees the campaigns their own sales reach, never 0 for lack of a brand. ML keeps narrowing it."""

    @pytest.fixture()
    def visibles(self, monkeypatch) -> list:
        llamadas: list = []

        def remanentes(_db, _desde, _hasta, _items, *, visibles=None) -> Remanente:
            llamadas.append(visibles)
            return Remanente(Decimal("0"), 0, 0)

        monkeypatch.setattr(board, "remanentes", remanentes)
        return llamadas

    @pytest.mark.parametrize("canal", ["fuera", "todo"])
    def test_fuera_and_todo_never_narrow_it_by_brand(self, vendedor_uno, visibles, canal) -> None:
        _get(vendedor_uno, canal=canal)

        assert visibles and all(v is None for v in visibles)

    def test_ml_narrows_it_to_the_users_brands(self, vendedor_uno, visibles) -> None:
        _get(vendedor_uno, canal="ml")

        assert visibles and all(v is not None for v in visibles)
