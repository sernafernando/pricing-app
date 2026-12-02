"""Migration `20261210_combo_componentes_historial` on a real Postgres.

Owner rule L0212-gbp-18: a bill of materials edited today must never re-cost an earlier combo sale. The migration keeps
the dated history the costo SI reader sums a combo with: today's pairs in force since always, and a trigger that dates
every later edit. Its trigger is the live one (`combos.historial`) and the table is what the model declares."""

from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import date
from decimal import Decimal
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text

from app.models.combo_componente import ComboComponente, ComboComponenteHistorial
from app.services.combos import historial
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_VERSIONS = os.path.join(_BACKEND, "alembic", "versions")
_REVISION = "20261210_combo_componentes_historial"


def _module():
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", os.path.join(_VERSIONS, f"{_REVISION}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    """A throwaway schema (first on `search_path`) with `combo_componentes` holding one combo of two parts."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"cc_hist_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            ComboComponente.__table__.create(bind=conn)
            conn.execute(
                text(
                    "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (1, 2, 1), (1, 3, 2)"
                )
            )
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _historia(engine: Engine) -> list:
    with engine.connect() as conn:
        return [
            tuple(f)
            for f in conn.execute(
                text(
                    "SELECT componente_item_id, cantidad, desde, hasta FROM combo_componentes_historial"
                    " ORDER BY componente_item_id, desde NULLS FIRST"
                )
            )
        ]


def test_revises_the_main_head_and_is_the_only_head() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20261220_commercial_transactions_borrado_en_gbp")
    script = ScriptDirectory.from_config(Config(os.path.join(_BACKEND, "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    assert _REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}


def test_the_frozen_trigger_is_the_live_one() -> None:
    module = _module()
    assert module._TRIGGER_SQL == historial.UPGRADE_SQL
    assert module._BACKFILL_SQL == historial.BACKFILL_SQL


@pytest.mark.postgres
def test_upgrade_backfills_today_bom_since_always_and_dates_later_edits(engine: Engine) -> None:
    _step(engine, "upgrade")
    assert _historia(engine) == [(2, Decimal("1.0000"), None, None), (3, Decimal("2.0000"), None, None)]
    with engine.connect() as conn:
        columnas = {
            c[0]
            for c in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'combo_componentes_historial' AND table_schema = current_schema()"
                )
            )
        }
    assert columnas == {c.name for c in ComboComponenteHistorial.__table__.columns}

    with engine.begin() as conn:
        conn.execute(text("UPDATE combo_componentes SET cantidad = 5 WHERE componente_item_id = 3"))
        conn.execute(
            text("INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (1, 4, 1)")
        )

    hoy = date.today()
    assert _historia(engine) == [
        (2, Decimal("1.0000"), None, None),
        (3, Decimal("2.0000"), None, hoy),
        (3, Decimal("5.0000"), hoy, None),
        (4, Decimal("1.0000"), hoy, None),
    ]


@pytest.mark.postgres
def test_downgrade_drops_the_history_and_the_bom_keeps_working(engine: Engine) -> None:
    _step(engine, "upgrade")
    _step(engine, "downgrade")

    with engine.begin() as conn:
        conn.execute(text("UPDATE combo_componentes SET cantidad = 9 WHERE componente_item_id = 2"))
        assert conn.execute(text("SELECT to_regclass('combo_componentes_historial')")).scalar() is None
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
                    " WHERE t.tgname = 'combo_componentes_historial_trg'"
                    " AND c.relnamespace = current_schema()::regnamespace"
                )
            ).scalar()
            == 0
        )
