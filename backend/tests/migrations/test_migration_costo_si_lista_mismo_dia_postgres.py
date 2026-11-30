"""Migration `20261126_costo_si_lista_mismo_dia`: a list 1 cost row from the GBP sync queues its product from the row's
day (owner L45); an unchanged re-write and another list queue nothing; the downgrade drops the triggers."""

from __future__ import annotations

import os
from datetime import date, datetime
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

from app.services.costo_si import queue
from tests.migrations.test_migration_costo_si_drop_full_postgres import _step
from tests.migrations.test_migration_costo_si_postgres import _NUEVAS, _triggers
from tests.migrations.test_migration_costo_si_triggers_erp_postgres import _module
from tests.services.costo_si import _world as w
from tests.services.sell._schema import throwaway_schema

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261126_costo_si_lista_mismo_dia"
_LISTA = {"costo_si_lista", "costo_si_lista_cambio"}


@pytest.fixture
def migrada() -> Iterator[Engine]:
    tablas = [t for t in w.TABLES if t.name not in _NUEVAS]
    with throwaway_schema("costo_si_lista_mismo_dia", tablas, w.STUBS) as engine:
        for revision in (
            "20261125_costo_si",
            "20261125_costo_si_drop_full",
            "20261125_costo_si_bono_unidad",
            "20261126_costo_si_triggers_erp",
        ):
            _step(engine, revision, "upgrade")
        yield engine


def test_it_chains_on_the_catalog_competition_source_revision_and_reaches_the_head() -> None:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_revision(_REVISION).down_revision == "20261130_catalog_competition_source"
    (head,) = script.get_heads()
    assert _REVISION in {r.revision for r in script.iterate_revisions(head, "base")}


def test_the_frozen_copies_are_the_live_definition() -> None:
    module = _module(_REVISION)
    assert (module.UPGRADE_SQL_LISTA, module.DOWNGRADE_SQL_LISTA) == (
        queue.UPGRADE_SQL_LISTA,
        queue.DOWNGRADE_SQL_LISTA,
    )


def _fila(engine: Engine, iclh_id: int, coslis: int, precio: str, cuando: datetime) -> list:
    w.run(engine, "DELETE FROM costo_si_dirty")
    w.run(
        engine,
        "INSERT INTO tb_item_cost_list_history (iclh_id, coslis_id, item_id, iclh_price, curr_id, iclh_cd) "
        "VALUES (:id, :l, 5501, :p, 2, :cd)",
        id=iclh_id,
        l=coslis,
        p=precio,
        cd=cuando,
    )
    return w.encolados(engine)


@pytest.mark.postgres
def test_upgrade_queues_a_list_row_and_downgrade_does_not(migrada: Engine) -> None:
    w.producto(migrada, 5501)
    assert _fila(migrada, 1, 1, "10", datetime(2026, 11, 20, 9)) == []
    antes = _triggers(migrada)

    _step(migrada, _REVISION, "upgrade")
    assert _triggers(migrada) == antes | _LISTA
    assert _fila(migrada, 2, 1, "11", datetime(2026, 11, 21, 9)) == [(5501, date(2026, 11, 21))]
    assert _fila(migrada, 3, 2, "12", datetime(2026, 11, 22, 9)) == []  # another list
    w.run(migrada, "UPDATE tb_item_cost_list_history SET iclh_price = 11 WHERE iclh_id = 2")  # unchanged re-write
    assert w.encolados(migrada) == []

    _step(migrada, _REVISION, "upgrade")  # a re-run replaces, never duplicates or fails
    assert _triggers(migrada) == antes | _LISTA

    _step(migrada, _REVISION, "downgrade")
    assert _triggers(migrada) == antes
    assert _fila(migrada, 4, 1, "13", datetime(2026, 11, 23, 9)) == []
