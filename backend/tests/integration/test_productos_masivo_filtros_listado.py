"""The mass writes run over the set the Productos list shows (handoffs/tech-debt-harvest-1012.md, top 5 #3).

`calcular-web-masivo`, `calcular-pvp-masivo` and `recalcular-cuotas-masivo` receive the list's `filtros`. The MLA
filters (`con_mla`, `estado_mla`) and `nuevos_ultimos_7_dias` must narrow the write exactly as they narrow the list:
a wider set is a price written on a product nobody saw on screen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.api.endpoints.productos_listing import listar_productos
from app.api.endpoints.productos_pricing import calcular_pvp_masivo, calcular_web_masivo, recalcular_cuotas_masivo
from app.api.endpoints.productos_shared import (
    CalculoPVPMasivoRequest,
    CalculoWebMasivoRequest,
    RecalcularCuotasMasivoRequest,
)
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.producto import ProductoERP, ProductoPricing
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)
from tests.integration.test_productos_masivo_cross_db_filters import _seed_user
from tests.integration.test_productos_masivo_item_ids import PVP, WEB, _loaded, _touched
from tests.integration.test_productos_official_store_filter import _patch_tienda_nube
from tests.ml_links import link_publication

pytestmark = pytest.mark.usefixtures("costo_si_lista")

ACTIVA, PAUSADA = 2, 3  # optval_statusId: 2 (or none) is an active publication


@pytest.fixture
def usuario(db):
    """1: an active MLA, synced long ago. 2: only a paused MLA, synced today. 3: no MLA, synced long ago."""
    viejo = datetime.now(UTC) - timedelta(days=30)
    for item_id, sync in ((1, viejo), (2, datetime.now(UTC)), (3, viejo)):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"COD{item_id}",
                descripcion=f"Producto {item_id}",
                marca="MARCA",
                activo=True,
                stock=5,
                costo=100.0,
                iva=21.0,
                fecha_sync=sync,
            )
        )
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=1000.0, precio_pvp=1000.0))
    db.add(MercadoLibreItemPublicado(mlp_id=11, item_id=1, optval_statusId=ACTIVA))
    db.add(MercadoLibreItemPublicado(mlp_id=12, item_id=2, optval_statusId=PAUSADA))
    link_publication(db, "MLA11", 1)
    link_publication(db, "MLA12", 2, status="paused")
    user = _seed_user(db)
    db.commit()
    _patch_tienda_nube(db)
    return user


FILTROS = [
    pytest.param({"con_mla": True}, {1, 2}, id="con_mla"),
    pytest.param({"con_mla": False}, {3}, id="sin_mla"),
    pytest.param({"estado_mla": "activa"}, {1}, id="estado_activa"),
    pytest.param({"estado_mla": "pausada"}, {2}, id="estado_pausada"),
    pytest.param({"nuevos_ultimos_7_dias": True}, {2}, id="nuevos_7_dias"),
]


def _listados(db, filtros) -> set[int]:
    lector = SimpleNamespace(id=1, es_superadmin=False, _permisos_cache=set())
    result = listar_productos(db=db, current_user=lector, page=1, page_size=50, **filtros)
    return {p.item_id for p in result.productos}


def _escritos(db, endpoint, model, base, filtros, user) -> set[int]:
    antes = _touched(db)
    endpoint(request=model(**base, filtros=filtros), db=db, current_user=user)
    despues = _touched(db)
    return {item_id for item_id, cuando in despues.items() if cuando != antes[item_id]}


@pytest.mark.parametrize("filtros, esperado", FILTROS)
class TestElMasivoEsElListado:
    def test_the_list_itself(self, db, usuario, filtros, esperado) -> None:
        assert _listados(db, filtros) == esperado

    def test_calcular_web_masivo(self, db, usuario, filtros, esperado) -> None:
        assert _escritos(db, calcular_web_masivo, CalculoWebMasivoRequest, WEB, filtros, usuario) == esperado

    def test_calcular_pvp_masivo(self, db, usuario, filtros, esperado) -> None:
        assert _escritos(db, calcular_pvp_masivo, CalculoPVPMasivoRequest, PVP, filtros, usuario) == esperado

    @pytest.mark.parametrize("lista_tipo", ["web", "pvp"])
    def test_recalcular_cuotas_masivo(self, db, monkeypatch, usuario, filtros, esperado, lista_tipo) -> None:
        cargados = _loaded(monkeypatch)
        recalcular_cuotas_masivo(
            request=RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, filtros=filtros), db=db, current_user=usuario
        )
        assert cargados == [sorted(esperado)]
