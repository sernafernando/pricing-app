"""Migration `20261126_costo_si_triggers_erp`: the GBP sync queues the product of a new purchase invoice line (owner
L45) and a lump-sum bonus queues its products; the downgrade drops the two triggers and restores the bono function of
`20261125_costo_si_bono_unidad`."""

from __future__ import annotations

import importlib.util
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
from tests.services.costo_si import _world as w
from tests.services.sell._schema import throwaway_schema

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261126_costo_si_triggers_erp"
_ANTERIOR = "20261126_combo_componentes_cantidad_negativa"
_ERP = {"costo_si_erp_ct", "costo_si_erp_item"}


def _module(revision: str = _REVISION):
    path = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{revision}.py")
    spec = importlib.util.spec_from_file_location(f"{revision}_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def migrada() -> Iterator[Engine]:
    tablas = [t for t in w.TABLES if t.name not in _NUEVAS]
    with throwaway_schema("costo_si_triggers_erp", tablas, w.STUBS) as engine:
        for revision in ("20261125_costo_si", "20261125_costo_si_drop_full", "20261125_costo_si_bono_unidad"):
            _step(engine, revision, "upgrade")
        w.run(
            engine,
            "INSERT INTO tb_sale_document (sd_id, sd_desc, sd_ispurchase, sd_plusorminus) "
            "VALUES (101, 'Factura compra', true, 1)",
        )
        yield engine


def test_it_chains_on_the_negative_combo_quantity_revision_and_reaches_the_head() -> None:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_revision(_REVISION).down_revision == _ANTERIOR
    (head,) = script.get_heads()
    assert _REVISION in {r.revision for r in script.iterate_revisions(head, "base")}


def test_the_frozen_copies_are_the_live_definition() -> None:
    module = _module()
    assert (module.UPGRADE_SQL_ERP, module.DOWNGRADE_SQL_ERP) == (queue.UPGRADE_SQL_ERP, queue.DOWNGRADE_SQL_ERP)
    assert module.BONO_SQL == queue._BONO
    assert module.BONO_SQL_ANTERIOR == _module("20261125_costo_si_bono_unidad").BONO_SQL
    assert module.PRODUCTO_SQL == queue._PRODUCTO
    assert module.PRODUCTO_SQL_ANTERIOR in _module("20261125_costo_si").UPGRADE_SQL


def _factura(engine: Engine, ct: int) -> list:
    w.run(engine, "DELETE FROM costo_si_dirty")
    w.run(
        engine,
        "INSERT INTO tb_commercial_transactions (ct_transaction, bra_id, sd_id, ct_date, supp_id, ct_docnumber) "
        "VALUES (:ct, 1, 101, :d, 14, :n)",
        ct=ct,
        d=datetime(2026, 11, 26),
        n=f"0001-{ct}",
    )
    w.run(
        engine,
        "INSERT INTO tb_item_transactions (it_transaction, ct_transaction, bra_id, item_id, it_qty) "
        "VALUES (:it, :ct, 1, 5401, 10)",
        it=ct + 1,
        ct=ct,
    )
    return w.encolados(engine)


def _editar_bono(engine: Engine, bono: int, monto: int) -> list:
    w.run(engine, "DELETE FROM costo_si_dirty")
    w.run(engine, "UPDATE sell_in_bonos_marca SET monto_total = :m WHERE id = :b", m=monto, b=bono)
    return w.encolados(engine)


@pytest.mark.postgres
def test_upgrade_queues_invoices_and_lump_sums_and_downgrade_puts_it_back(migrada: Engine) -> None:
    w.producto(migrada, 5401)
    bono = w.bono_modelos(migrada, [5401], "porcentaje", "1", date(2026, 11, 1), date(2026, 12, 31))
    w.run(
        migrada,
        "UPDATE sell_in_bonos_marca SET tipo = 'monto_total', porcentaje = NULL, monto_total = 500,"
        " reparto_criterio = 'unidades' WHERE id = :b",
        b=bono,
    )
    assert (_factura(migrada, 900_010), _editar_bono(migrada, bono, 510)) == ([], [])
    antes = _triggers(migrada)

    _step(migrada, _REVISION, "upgrade")
    assert _triggers(migrada) == antes | _ERP
    assert _factura(migrada, 900_020) == [(5401, date(2026, 11, 26))]
    assert _editar_bono(migrada, bono, 520) == [(5401, date(2026, 11, 1))]

    _step(migrada, _REVISION, "upgrade")  # a re-run replaces, never duplicates or fails
    assert _triggers(migrada) == antes | _ERP

    _step(migrada, _REVISION, "downgrade")
    assert _triggers(migrada) == antes
    assert (_factura(migrada, 900_030), _editar_bono(migrada, bono, 530)) == ([], [])
