"""Migration `20261201_costo_si_override` (owner L69-L74, odd/tasks/costo-si-override.md S6/S7).

The upgrade creates `costo_si_overrides` and its trigger (a new or removed override requeues the product's costo SI
from the earlier day and the active sell out campaigns that reach it) and seeds `costo_si.override` for ADMIN. The
downgrade requeues the products that had one and their campaigns, and removes all of it. Real Postgres in a
throwaway schema (no `costo_si_pasos`, so the schema helper does not pre-create the table), invented data.
"""

from __future__ import annotations

import importlib.util
import os
from datetime import date
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text

from app.models.costo_si import CostoSiDirty
from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.rol import Rol
from app.services.costo_si import overrides_sql, queue
from app.services.sell_out import triggers as sell_out_triggers
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", "20261201_costo_si_override.py")
_CODIGO = "costo_si.override"
ITEM, OTRO = 41, 42
_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
    "INSERT INTO usuarios VALUES (7)",
    "CREATE TABLE productos_erp (item_id INTEGER PRIMARY KEY, marca TEXT, categoria TEXT, subcategoria_id INTEGER)",
    "CREATE TABLE sell_out_campanas (id BIGINT PRIMARY KEY, fecha_desde DATE, fecha_hasta DATE, estado TEXT)",
    "CREATE TABLE sell_out_campana_grupos (campana_id BIGINT, grupo_id BIGINT)",
    "CREATE TABLE offset_grupo_filtros (grupo_id BIGINT, marca TEXT, categoria TEXT, subcategoria_id INTEGER,"
    " item_id INTEGER)",
    "CREATE TABLE sell_out_dirty (campana_id BIGINT PRIMARY KEY, enqueued_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
    " attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT)",
]


def _module():
    spec = importlib.util.spec_from_file_location("costo_si_override_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(queue._ENCOLAR))
        conn.execute(text(sell_out_triggers.UPGRADE_SQL[0]))  # sell_out_alcance
        conn.execute(
            text(
                "INSERT INTO roles (id, codigo, nombre, es_sistema, orden, activo) "
                "VALUES (1, 'ADMIN', 'Admin', true, 1, true), (2, 'VENTAS', 'Ventas', false, 5, true)"
            )
        )
        conn.execute(text("INSERT INTO productos_erp VALUES (41, 'TP-LINK', 'REDES', 3), (42, 'OTRA', 'REDES', 3)"))
        # 1 reaches 41 by brand and ends 11-30; 2 reaches it too but ended 10-31; 3 reaches only 42.
        conn.execute(
            text(
                "INSERT INTO sell_out_campanas VALUES (1, '2026-11-01', '2026-11-30', 'activa'),"
                " (2, '2026-10-01', '2026-10-31', 'activa'), (3, '2026-11-01', '2026-11-30', 'activa')"
            )
        )
        conn.execute(text("INSERT INTO sell_out_campana_grupos VALUES (1, 10), (2, 10), (3, 30)"))
        conn.execute(text("INSERT INTO offset_grupo_filtros (grupo_id, marca) VALUES (10, 'TP-LINK'), (30, 'OTRA')"))


@pytest.fixture
def engine() -> Iterator[Engine]:
    tables = [Rol.__table__, Permiso.__table__, RolPermisoBase.__table__, UsuarioPermisoOverride.__table__]
    with throwaway_schema("costo_si_override_mig", [*tables, CostoSiDirty.__table__], _STUBS, after=_seed) as eng:
        yield eng


def _scalar(engine: Engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def _rows(engine: Engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql), params)]


def _insertar(conn, item_id: int, desde: str) -> int:
    return conn.execute(
        text(
            "INSERT INTO costo_si_overrides (item_id, fecha_desde, costo, moneda, se_actualiza, motivo, usuario_id) "
            "VALUES (:i, :d, 10, 'USD', true, 'test', 7) RETURNING id"
        ),
        {"i": item_id, "d": desde},
    ).scalar()


def test_its_trigger_sql_is_the_services_own() -> None:
    module = _module()

    assert (module.UPGRADE_SQL, module.DOWNGRADE_SQL) == (overrides_sql.UPGRADE_SQL, overrides_sql.DOWNGRADE_SQL)


def test_upgrade_creates_an_empty_table_and_queues_nothing(engine: Engine) -> None:
    _step(engine, "upgrade")

    assert _scalar(engine, "SELECT count(*) FROM costo_si_overrides") == 0
    assert _rows(engine, "SELECT * FROM costo_si_dirty") == []
    assert _rows(engine, "SELECT * FROM sell_out_dirty") == []


def test_upgrade_grants_the_override_permission_to_admin_only(engine: Engine) -> None:
    _step(engine, "upgrade")

    roles = _scalar(
        engine,
        "SELECT string_agg(r.codigo, ',' ORDER BY r.codigo) FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
        "JOIN permisos p ON p.id = rp.permiso_id WHERE p.codigo = :c",
        c=_CODIGO,
    )
    assert (_scalar(engine, "SELECT categoria FROM permisos WHERE codigo = :c", c=_CODIGO), roles) == (
        "productos",
        "ADMIN",
    )


def test_a_new_override_queues_its_product_and_the_campaigns_reaching_it_from_its_day(engine: Engine) -> None:
    _step(engine, "upgrade")

    with engine.begin() as conn:
        _insertar(conn, ITEM, "2026-11-03")

    assert _rows(engine, "SELECT item_id, desde FROM costo_si_dirty") == [(ITEM, date(2026, 11, 3))]
    assert _rows(engine, "SELECT campana_id FROM sell_out_dirty ORDER BY 1") == [(1,)]


def test_removing_or_moving_one_queues_from_the_earlier_day(engine: Engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        oid = _insertar(conn, ITEM, "2026-11-03")
        conn.execute(text("DELETE FROM costo_si_dirty"))
        conn.execute(text("DELETE FROM sell_out_dirty"))
        conn.execute(text("UPDATE costo_si_overrides SET fecha_desde = '2026-11-10' WHERE id = :o"), {"o": oid})
        movido = conn.execute(text("SELECT item_id, desde FROM costo_si_dirty")).all()
        conn.execute(text("DELETE FROM costo_si_dirty"))
        conn.execute(
            text(
                "UPDATE costo_si_overrides SET anulado_at = now(), anulado_por = 7, anulado_motivo = 'x' WHERE id = :o"
            ),
            {"o": oid},
        )
        quitado = conn.execute(text("SELECT item_id, desde FROM costo_si_dirty")).all()

    assert (movido, quitado) == ([(ITEM, date(2026, 11, 3))], [(ITEM, date(2026, 11, 10))])
    assert _rows(engine, "SELECT campana_id FROM sell_out_dirty ORDER BY 1") == [(1,)]


@pytest.mark.parametrize(
    ("columna", "valor", "restriccion"),
    [
        ("costo", "0", "ck_costo_si_overrides_costo_positivo"),
        ("moneda", "'EUR'", "ck_costo_si_overrides_moneda"),
        ("anulado_motivo", "'sin fecha'", "ck_costo_si_overrides_anulado_con_motivo"),
    ],
)
def test_a_zero_cost_another_currency_or_a_half_removal_is_refused(
    engine: Engine, columna: str, valor: str, restriccion: str
) -> None:
    _step(engine, "upgrade")

    with pytest.raises(Exception, match=restriccion):
        with engine.begin() as conn:
            oid = _insertar(conn, ITEM, "2026-11-03")
            conn.execute(text(f"UPDATE costo_si_overrides SET {columna} = {valor} WHERE id = :o"), {"o": oid})


def test_downgrade_requeues_the_products_and_campaigns_and_removes_everything(engine: Engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        _insertar(conn, ITEM, "2026-11-03")
        _insertar(conn, OTRO, "2026-11-05")
        conn.execute(
            text(
                "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                "SELECT 7, id, true FROM permisos WHERE codigo = :c"
            ),
            {"c": _CODIGO},
        )
        conn.execute(text("DELETE FROM costo_si_dirty"))
        conn.execute(text("DELETE FROM sell_out_dirty"))

    _step(engine, "downgrade")

    assert _rows(engine, "SELECT item_id, desde FROM costo_si_dirty ORDER BY 1") == [(ITEM, None), (OTRO, None)]
    assert _rows(engine, "SELECT campana_id FROM sell_out_dirty ORDER BY 1") == [(1,), (2,), (3,)]
    assert _scalar(engine, "SELECT to_regclass('costo_si_overrides')") is None
    assert _scalar(engine, "SELECT count(*) FROM pg_proc WHERE proname = 'costo_si_trg_override'") == 0
    assert _scalar(engine, "SELECT count(*) FROM permisos WHERE codigo = :c", c=_CODIGO) == 0
    assert _scalar(engine, "SELECT count(*) FROM usuarios_permisos_override") == 0
