"""The ventas por fuera and Tienda Nube readers leave out a GBP document flagged `borrado_en_gbp_at` (odd/tasks/
metricas-fuera-borrado-en-gbp.md S4, S6; live-GBP study §7.2): the guid sync flags a sale document GBP deleted or redid,
and its mirror copy must stop counting next to the real one.

- the metric crons (`agregar_metricas_fuera_ml`, `agregar_metricas_tienda_nube`) do not read it;
- the live listings (`GET /ventas-fuera-ml`, `GET /ventas-tienda-nube`) do not list it;
- the rows the crons already wrote for it stay in `ventas_fuera_ml_metricas` / `ventas_tienda_nube_metricas` (never
  rewritten nor deleted) and the old Ventas por fuera and the Tienda Nube endpoints hide them.

Same world as the costo SI tests of these readers (`test_metricas_fuera_tn_costo_si_postgres`). Invented data.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints import ventas_fuera_ml as ep_fuera

# `.__wrapped__`: the Tienda Nube readers without their ventas_tn.ver_ganancia blanking (tested over HTTP in
# tests/services/metricas_ml_legacy/test_endpoints_http_postgres.py).
from app.api.endpoints import ventas_tienda_nube as ep_tn
from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.scripts import agregar_metricas_tienda_nube as cron_tn
from tests.scripts import test_metricas_fuera_tn_costo_si_postgres as base
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

FLAG = datetime(2026, 11, 30, 3, 0)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_tn_borrado_gbp", base.TABLAS, base.STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    base._mundo(engine)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE tb_item_transactions, tb_commercial_transactions, tb_item, productos_erp, tipo_cambio,"
                " tb_item_cost_list_history, costo_si_pasos, costo_si_backups, combo_componentes,"
                " ventas_fuera_ml_metricas, ventas_tienda_nube_metricas"
            )
        )


def _documento(engine: Engine, df_id: int, item: int, qty: str) -> int:
    """One invoice of one line; its it_transaction."""
    (it,) = base._venta(engine, df_id, [{"item": item, "qty": qty, "precio": "1000"}])
    return it


def _marcar(engine: Engine, it: int) -> None:
    base._run(
        engine,
        "UPDATE tb_commercial_transactions SET borrado_en_gbp_at = :f"
        " WHERE ct_transaction = (SELECT ct_transaction FROM tb_item_transactions WHERE it_transaction = :it)",
        f=FLAG,
        it=it,
    )


@pytest.mark.parametrize("cron,df_id", base.CANALES)
def test_the_metric_crons_do_not_read_a_document_flagged_as_gone_from_gbp(engine, db, cron, df_id) -> None:
    vivo = _documento(engine, df_id, base.NB, "1")
    borrado = _documento(engine, df_id, base.MOUSE, "2")
    _marcar(engine, borrado)

    assert set(base._cron(db, cron)) == {vivo}


@pytest.mark.parametrize("endpoint,df_id", base.LISTADOS)
def test_the_live_listings_do_not_list_a_document_flagged_as_gone_from_gbp(engine, db, endpoint, df_id) -> None:
    vivo = _documento(engine, df_id, base.NB, "1")
    borrado = _documento(engine, df_id, base.MOUSE, "2")
    _marcar(engine, borrado)

    assert set(base._filas_listado(db, endpoint)) == {vivo}


def test_the_old_endpoints_hide_the_rows_already_written_for_a_flagged_document(engine, db) -> None:
    vivo = _documento(engine, base.DF_FUERA, base.NB, "1")
    borrado = _documento(engine, base.DF_FUERA, base.MOUSE, "2")
    cron_fuera.process_and_insert(
        db, cron_fuera.obtener_ventas_fuera_ml(db, f"{base.DESDE} 00:00:00", f"{base.HASTA} 23:59:59")
    )
    _marcar(engine, borrado)
    periodo = {"from_date": base.DESDE, "to_date": base.HASTA, "sucursal": None, "vendedor": None}
    filtros = {**periodo, "marca": None, "solo_sin_costo": False, "search": None}

    operaciones = ep_fuera.get_operaciones_desde_metricas(
        sm_alcance=None, ocultas=frozenset(), **filtros, limit=100, offset=0, db=db, current_user={}
    )
    total = ep_fuera.get_operaciones_count(sm_alcance=None, **filtros, db=db, current_user={})
    stats = ep_fuera.get_ventas_fuera_ml_stats(sm_alcance=None, ocultas=frozenset(), **periodo, db=db, current_user={})
    marcas = ep_fuera.get_ventas_fuera_ml_por_marca(
        sm_alcance=None, ocultas=frozenset(), **periodo, limit=50, db=db, current_user={}
    )
    top = ep_fuera.get_top_productos_fuera_ml(
        sm_alcance=None, **periodo, limit=20, orden="unidades", db=db, current_user={}
    )

    assert [o["id_operacion"] for o in operaciones] == [vivo]
    assert total == {"total": 1}
    assert (stats["total_ventas"], stats["total_unidades"]) == (1, 1.0)
    assert [m["total_ventas"] for m in marcas] == [1]
    assert [p["item_id"] for p in top] == [base.NB]
    # the stored rows are never rewritten nor deleted: un-flagging shows them again
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ventas_fuera_ml_metricas")).scalar() == 2


def test_the_tienda_nube_endpoints_hide_the_rows_already_written_for_a_flagged_document(engine, db) -> None:
    vivo = _documento(engine, base.DF_TN, base.NB, "1")
    borrado = _documento(engine, base.DF_TN, base.MOUSE, "2")
    cron_tn.process_and_insert(
        db, cron_tn.obtener_ventas_tienda_nube(db, f"{base.DESDE} 00:00:00", f"{base.HASTA} 23:59:59")
    )
    # this world seeds no tb_category: give both rows one, the por-categoria screens skip rows without it
    base._run(engine, "UPDATE ventas_tienda_nube_metricas SET categoria = 'Notebooks', subcategoria = 'Gamer'")
    _marcar(engine, borrado)
    periodo = {"from_date": base.DESDE, "to_date": base.HASTA}
    sucursal = {**periodo, "sucursal": None, "vendedor": None}
    filtros = {**sucursal, "marca": None, "solo_sin_costo": False, "search": None}

    operaciones = ep_tn.get_operaciones_tn_desde_metricas.__wrapped__(
        **filtros, limit=100, offset=0, db=db, current_user={}
    )
    total = ep_tn.get_operaciones_tn_count(**filtros, db=db, current_user={})
    stats = ep_tn.get_ventas_tienda_nube_stats.__wrapped__(**sucursal, db=db, current_user={})
    marcas = ep_tn.get_ventas_tienda_nube_por_marca.__wrapped__(**sucursal, limit=50, db=db, current_user={})
    top = ep_tn.get_top_productos_tienda_nube.__wrapped__(
        **sucursal, limit=20, orden="unidades", db=db, current_user={}
    )
    categorias = ep_tn.get_ventas_tienda_nube_por_categoria.__wrapped__(**periodo, limit=50, db=db, current_user={})
    subcategorias = ep_tn.get_ventas_tienda_nube_por_subcategoria.__wrapped__(
        **periodo, categoria=None, limit=50, db=db, current_user={}
    )

    assert [o["id_operacion"] for o in operaciones] == [vivo]
    assert total == {"total": 1}
    assert (stats["total_ventas"], stats["total_unidades"]) == (1, 1.0)
    assert [m["total_ventas"] for m in marcas] == [1]
    assert [p["item_id"] for p in top] == [base.NB]
    assert [c["total_ventas"] for c in categorias] == [1]
    assert [c["total_ventas"] for c in subcategorias] == [1]
    # the stored rows are never rewritten nor deleted: un-flagging shows them again
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ventas_tienda_nube_metricas")).scalar() == 2
