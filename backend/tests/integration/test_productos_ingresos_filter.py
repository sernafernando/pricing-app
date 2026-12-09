"""D3d: the "Ingresos" filter (`ingreso` = nuevos | reingresos, `ingreso_dias`, 7 by default) on Productos, Tienda
and the cards. The reader of the arrivals is a stand-in here
(`tests/ingresos_fijos.py`); what it reads is tested on Postgres in `tests/services/test_ingresos_stock_postgres.py`."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.endpoints.productos_listing import listar_productos, listar_productos_tienda
from app.api.endpoints.productos_shared import aplicar_filtros_cross_db_masivo
from app.api.endpoints.productos_stats import obtener_stats_dinamicos
from app.models.producto import ProductoERP
from app.services.tienda_filtros import FiltrosTienda, aplicar_filtros_tienda
from tests.integration.test_productos_official_store_filter import _make_producto, _patch_tienda_nube
from tests.integration.test_productos_tienda_orden import _guard_incompatible_raw_sql
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (fixture)

pytestmark = pytest.mark.usefixtures("costo_si_lista")


def _usuario() -> SimpleNamespace:
    # No permissions: the Tienda list asks for `productos.ver_costos` (PermisosService reads these two attributes).
    return SimpleNamespace(id=1, es_superadmin=False, _permisos_cache=set())


@pytest.fixture
def tres(db):
    for item_id in (1, 2, 3):
        db.add(_make_producto(item_id))
    db.commit()
    _patch_tienda_nube(db)


def _listar(db, **params):
    return listar_productos(db=db, current_user=_usuario(), page=1, page_size=50, **params)


class TestProductos:
    def test_reingresos_of_a_period_are_the_reader_s_products(self, db, tres, ingresos_fijos) -> None:
        ingresos_fijos.reingresos = {2}
        ingresos_fijos.nuevos = {3}

        result = _listar(db, ingreso="reingresos", ingreso_dias=15)

        assert [p.item_id for p in result.productos] == [2]
        assert ingresos_fijos.pedidos == [("reingresos", 15)]

    def test_the_period_is_7_days_by_default(self, db, tres, ingresos_fijos) -> None:
        ingresos_fijos.nuevos = {1, 3}

        result = _listar(db, ingreso="nuevos")

        assert sorted(p.item_id for p in result.productos) == [1, 3]
        assert ingresos_fijos.pedidos == [("nuevos", 7)]

    def test_without_the_filter_the_list_is_whole_and_the_reader_is_not_asked(self, db, tres, ingresos_fijos) -> None:
        assert _listar(db).total == 3
        assert ingresos_fijos.pedidos == []

    def test_an_unknown_kind_is_refused(self, db, tres, ingresos_fijos) -> None:
        with pytest.raises(Exception) as exc:
            _listar(db, ingreso="todos")
        assert getattr(exc.value, "status_code", None) == 400


class TestTienda:
    def test_the_shared_tienda_filters_take_the_kind_and_the_period(self, db, tres, ingresos_fijos) -> None:
        # The Tienda list, its exports (`vista=tienda`) and calcular-web-masivo all filter through `FiltrosTienda`.
        ingresos_fijos.reingresos = {1, 3}
        filtros = FiltrosTienda.desde_parametros({"ingreso": "reingresos", "ingreso_dias": "30"})

        query = aplicar_filtros_tienda(db.query(ProductoERP), db, filtros)

        assert sorted(p.item_id for p in query.all()) == [1, 3]
        assert ingresos_fijos.pedidos == [("reingresos", 30)]

    def test_the_tienda_list_filters_and_carries_the_pending_units(self, db, tres, ingresos_fijos) -> None:
        ingresos_fijos.nuevos = {1, 2}
        _guard_incompatible_raw_sql(db)

        result = listar_productos_tienda(
            db=db,
            current_user=_usuario(),
            page=1,
            page_size=50,
            filtros=FiltrosTienda.desde_parametros({"ingreso": "nuevos", "ingreso_dias": "60"}),
        )

        assert sorted(p.item_id for p in result.productos) == [1, 2]
        assert ingresos_fijos.pedidos == [("nuevos", 60)]


class TestStats:
    def test_the_cards_count_only_the_filtered_products(self, db, tres, ingresos_fijos) -> None:
        ingresos_fijos.reingresos = {3}

        stats = obtener_stats_dinamicos(db=db, current_user=_usuario(), ingreso="reingresos")

        assert stats["total_productos"] == 1
        assert ingresos_fijos.pedidos == [("reingresos", 7)]


class TestMasivos:
    def test_the_mass_writes_run_only_over_the_filtered_products(self, db, tres, ingresos_fijos) -> None:
        # calcular-web-masivo, calcular-pvp-masivo and recalcular-cuotas-masivo share this fold: a mass write over
        # "Reingresos" must never widen to the whole catalog.
        ingresos_fijos.reingresos = {2}

        query = aplicar_filtros_cross_db_masivo(
            db.query(ProductoERP), db, {"ingreso": "reingresos", "ingreso_dias": 30}
        )

        assert [p.item_id for p in query.all()] == [2]
        assert ingresos_fijos.pedidos == [("reingresos", 30)]
