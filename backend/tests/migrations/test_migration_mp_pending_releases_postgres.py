"""Migration `20270209_mp_pending_releases` on a real Postgres: the tables are the models', and a clean downgrade."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, MetaData, text

from app.models.mercadopago_releases import MpReleaseDay, MpReleasePayment
from tests.conftest import _restore_pristine_pg_types
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270209_mp_pending_releases.py"
_TABLES = ("mp_release_days", "mp_release_payments")


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(module, step)()


def test_upgrade_and_downgrade() -> None:
    with throwaway_schema("mig_mp_rel", [], []) as engine:
        _step(engine, "upgrade")
        _restore_pristine_pg_types([MpReleaseDay.__table__, MpReleasePayment.__table__])
        metadata = MetaData()
        for model in (MpReleaseDay, MpReleasePayment):
            model.__table__.to_metadata(metadata)
        opts = {"compare_type": True, "include_object": lambda _, name, kind, *__: kind != "table" or name in _TABLES}
        with engine.connect() as conn:
            assert compare_metadata(MigrationContext.configure(conn, opts=opts), metadata) == []
        _step(engine, "downgrade")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('mp_release_days')")).scalar() is None
