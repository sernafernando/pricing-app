"""Migration `20261202_sell_in_factura_items` (sell in factura items, design §3) on a real Postgres: the groups table,
the item list columns and their one-value CHECK, the purchase line's own %, the group trigger, and the downgrade.
The tables it alters are created with their production shape before it (stand-ins of the columns it reads)."""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from psycopg2.errors import CheckViolation, ForeignKeyViolation, UniqueViolation
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from app.services.sell_in import bono_queue
from tests.services.sell._schema import throwaway_schema

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261202_sell_in_factura_items"
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{_REVISION}.py")
_STUBS = [
    "CREATE TABLE sell_in_bonos_marca (id BIGSERIAL PRIMARY KEY, alcance VARCHAR(16) NOT NULL, "
    "estado VARCHAR(16) NOT NULL DEFAULT 'activa')",
    "INSERT INTO sell_in_bonos_marca (id, alcance) VALUES (1, 'factura'), (2, 'modelos'), (3, 'factura')",
    """CREATE TABLE sell_in_bono_items (
        id BIGSERIAL PRIMARY KEY,
        bono_id BIGINT NOT NULL REFERENCES sell_in_bonos_marca (id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL,
        monto_unit NUMERIC(18, 2),
        porcentaje NUMERIC(7, 4),
        CONSTRAINT uq_sell_in_bono_items_bono_item UNIQUE (bono_id, item_id),
        CONSTRAINT ck_sell_in_bono_items_un_valor CHECK (monto_unit IS NULL OR porcentaje IS NULL)
    )""",
    "INSERT INTO sell_in_bono_items (bono_id, item_id, porcentaje) VALUES (2, 2964, 8)",
    "CREATE TABLE sell_in_compra_items (id BIGSERIAL PRIMARY KEY, compra_id BIGINT, item_id INTEGER, "
    "cantidad INTEGER, costo_base_unit NUMERIC(18, 6), monto_asignado NUMERIC(18, 2))",
    "INSERT INTO sell_in_compra_items (compra_id, item_id, cantidad, costo_base_unit, monto_asignado) "
    "VALUES (1, 2964, 10, 40, 28)",
    "CREATE TABLE sell_in_bono_dirty (tipo VARCHAR(8), ref BIGINT, enqueued_at TIMESTAMPTZ DEFAULT now(), "
    "attempts INTEGER DEFAULT 0, last_error TEXT, PRIMARY KEY (tipo, ref))",
]


def _module():
    spec = importlib.util.spec_from_file_location("sell_in_factura_items_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_module(), step)()


def _funcion_de_items(engine: Engine) -> None:
    """The item trigger's function, as the queue installs it (the group trigger reuses it)."""
    [sentencia] = [
        s for s in bono_queue.UPGRADE_SQL if "CREATE OR REPLACE FUNCTION sell_in_bono_enqueue_bono_item()" in s
    ]
    with engine.begin() as conn:
        conn.execute(text(sentencia))


@pytest.fixture
def before() -> Iterator[Engine]:
    with throwaway_schema("si_factura_items", [], _STUBS, after=_funcion_de_items) as engine:
        yield engine


def _exec(engine: Engine, sql: str, **params) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _columnas(engine: Engine, tabla: str) -> list:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text(
                    "SELECT column_name, data_type, numeric_precision, numeric_scale, is_nullable, column_default "
                    "FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :t "
                    "ORDER BY ordinal_position"
                ),
                {"t": tabla},
            )
        ]


def _rechaza(engine: Engine, sql: str, error: type, **params) -> None:
    with pytest.raises(IntegrityError) as caught:
        _exec(engine, sql, **params)
    assert isinstance(caught.value.orig, error)


def test_it_revises_the_main_head_and_leaves_one_head() -> None:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_revision(_REVISION).down_revision == "20261201_web_transf_sigue_clasica"
    assert len(script.get_heads()) == 1  # no divergent heads; a later revision may sit on top of this one


def test_the_frozen_group_trigger_is_the_live_one() -> None:
    def norm(s: str) -> str:
        return " ".join(s.split())

    assert [norm(s) for s in _module().TRIGGER_GRUPOS[1:]] == [norm(s) for s in bono_queue.GRUPOS_SQL]


@pytest.mark.postgres
def test_upgrade_adds_the_columns_without_touching_existing_rows(before: Engine) -> None:
    _step(before, "upgrade")
    _step(before, "upgrade")  # idempotent

    columnas = {c[0]: c for c in _columnas(before, "sell_in_bono_items")}
    assert columnas["grupo_id"][1:5] == ("bigint", 64, 0, "YES")
    assert columnas["sin_descuento"][1:] == ("boolean", None, None, "NO", "false")
    assert {c[0]: c for c in _columnas(before, "sell_in_compra_items")}["porcentaje"][1:5] == (
        "numeric",
        7,
        4,
        "YES",
    )
    with before.connect() as conn:
        assert tuple(
            conn.execute(text("SELECT porcentaje, grupo_id, sin_descuento FROM sell_in_bono_items")).one()
        ) == (8, None, False)
        assert conn.execute(text("SELECT porcentaje FROM sell_in_compra_items")).scalar() is None


@pytest.mark.postgres
@pytest.mark.parametrize(
    "valores",
    [
        "porcentaje = 5, sin_descuento = true",
        "monto_unit = 1, sin_descuento = true",
        "porcentaje = 5, grupo_id = :g",
        "sin_descuento = true, grupo_id = :g",
    ],
)
def test_an_item_carries_at_most_one_value(before: Engine, valores: str) -> None:
    _step(before, "upgrade")
    _exec(
        before,
        "INSERT INTO sell_in_bono_grupos (id, bono_id, nombre, tipo, porcentaje) VALUES (10, 1, 'G', 'porcentaje', 5)",
    )
    _exec(before, "INSERT INTO sell_in_bono_items (bono_id, item_id) VALUES (1, 950)")
    _rechaza(before, f"UPDATE sell_in_bono_items SET {valores} WHERE item_id = 950", CheckViolation, g=10)


@pytest.mark.postgres
@pytest.mark.parametrize(
    "fila",
    [
        "'porcentaje', 0, NULL, NULL, NULL",
        "'porcentaje', 101, NULL, NULL, NULL",
        "'porcentaje', 5, 1, NULL, NULL",
        "'por_unidad', NULL, NULL, NULL, NULL",
        "'monto_total', NULL, NULL, 100, NULL",
        "'monto_total', NULL, NULL, 100, 'otro'",
        "'porcentaje', 5, NULL, NULL, 'iguales'",
        "'otro', 5, NULL, NULL, NULL",
    ],
)
def test_a_group_carries_exactly_the_value_of_its_kind(before: Engine, fila: str) -> None:
    _step(before, "upgrade")
    _rechaza(
        before,
        "INSERT INTO sell_in_bono_grupos (bono_id, nombre, tipo, porcentaje, monto_unit, monto_total, "
        f"reparto_criterio) VALUES (1, 'G', {fila})",
        CheckViolation,
    )


@pytest.mark.postgres
def test_an_item_names_a_group_of_its_own_bonus_and_goes_with_it(before: Engine) -> None:
    _step(before, "upgrade")
    _exec(
        before,
        "INSERT INTO sell_in_bono_grupos (id, bono_id, nombre, tipo, monto_total, reparto_criterio) "
        "VALUES (10, 1, 'Fijo', 'monto_total', 90, 'unidades')",
    )
    _rechaza(
        before, "INSERT INTO sell_in_bono_items (bono_id, item_id, grupo_id) VALUES (3, 950, 10)", ForeignKeyViolation
    )
    _rechaza(
        before,
        "INSERT INTO sell_in_bono_grupos (bono_id, nombre, tipo, porcentaje) VALUES (1, 'Fijo', 'porcentaje', 5)",
        UniqueViolation,
    )
    _exec(before, "INSERT INTO sell_in_bono_items (bono_id, item_id, grupo_id) VALUES (1, 950, 10)")
    _exec(before, "DELETE FROM sell_in_bono_grupos WHERE id = 10")
    with before.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sell_in_bono_items WHERE bono_id = 1")).scalar() == 0


@pytest.mark.postgres
def test_a_group_change_queues_its_active_bonus(before: Engine) -> None:
    _step(before, "upgrade")
    _exec(
        before,
        "INSERT INTO sell_in_bono_grupos (id, bono_id, nombre, tipo, porcentaje) VALUES (10, 1, 'G', 'porcentaje', 5)",
    )
    with before.connect() as conn:
        assert conn.execute(text("SELECT tipo, ref FROM sell_in_bono_dirty")).all() == [("bono", 1)]


@pytest.mark.postgres
def test_downgrade_removes_everything_and_drops_only_the_invoice_bonuses_rows(before: Engine) -> None:
    _step(before, "upgrade")
    _exec(
        before,
        "INSERT INTO sell_in_bono_grupos (id, bono_id, nombre, tipo, porcentaje) VALUES (10, 1, 'G', 'porcentaje', 5)",
    )
    _exec(before, "INSERT INTO sell_in_bono_items (bono_id, item_id, grupo_id) VALUES (1, 950, 10)")
    _exec(before, "INSERT INTO sell_in_bono_items (bono_id, item_id, porcentaje) VALUES (3, 950, 8)")
    _exec(before, "UPDATE sell_in_compra_items SET porcentaje = 7")

    _step(before, "downgrade")
    _step(before, "downgrade")  # idempotent

    assert [c[0] for c in _columnas(before, "sell_in_bono_items")] == [
        "id",
        "bono_id",
        "item_id",
        "monto_unit",
        "porcentaje",
    ]
    assert "porcentaje" not in [c[0] for c in _columnas(before, "sell_in_compra_items")]
    assert _columnas(before, "sell_in_bono_grupos") == []
    with before.connect() as conn:
        # The models bonus keeps its model and its own %; the invoice bonuses lose their item list.
        assert conn.execute(text("SELECT bono_id, item_id, porcentaje FROM sell_in_bono_items")).all() == [(2, 2964, 8)]
    _rechaza(
        before,
        "INSERT INTO sell_in_bono_items (bono_id, item_id, monto_unit, porcentaje) VALUES (2, 1, 1, 1)",
        CheckViolation,
    )


@pytest.mark.postgres
@pytest.mark.parametrize("step", ["upgrade", "downgrade"])
def test_it_restores_the_lock_timeout_the_transaction_had(before: Engine, step: str) -> None:
    if step == "downgrade":
        _step(before, "upgrade")
    with before.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            conn.exec_driver_sql("SET LOCAL lock_timeout = '42s'")
            getattr(_module(), step)()
            assert conn.exec_driver_sql("SHOW lock_timeout").scalar() == "42s"
