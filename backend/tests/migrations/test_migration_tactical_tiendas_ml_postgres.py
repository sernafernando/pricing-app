"""Migration `20261202_tactical_tiendas_ml` on a real Postgres: an `ml` row is accepted, nothing stored changes."""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, InternalError, ProgrammingError

from tests.migrations.test_migration_tacticals_tiendas_postgres import _STUBS
from tests.services.sell._schema import throwaway_schema

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_ANTERIOR = "20261107_tacticals_tiendas"
_REVISION = "20261202_tactical_tiendas_ml"


def _step(engine: Engine, revision: str, step: str) -> None:
    spec = importlib.util.spec_from_file_location(f"{revision}_migration", os.path.join(_VERSIONS, f"{revision}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


def _filas(engine: Engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT tactical_id, tipo, store_id FROM tactical_tiendas ORDER BY id")).all()


def _insertar(engine: Engine, tipo: str, store_id=None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO tactical_tiendas (tactical_id, tipo, store_id) VALUES (1, :t, :s)"),
            {"t": tipo, "s": store_id},
        )


@pytest.fixture
def engine() -> Iterator[Engine]:
    with throwaway_schema("tactical_tiendas_ml_mig", (), _STUBS) as engine:
        _step(engine, _ANTERIOR, "upgrade")  # the tactical gets its backfilled `fuera` and `tienda_nube` rows
        _insertar(engine, "oficial", 57997)
        yield engine


@pytest.mark.postgres
class TestUpgrade:
    def test_no_stored_row_changes(self, engine: Engine) -> None:
        antes = _filas(engine)

        _step(engine, _REVISION, "upgrade")

        assert _filas(engine) == antes == [(1, "fuera", None), (1, "tienda_nube", None), (1, "oficial", 57997)]

    def test_an_ml_row_is_accepted_once_and_without_a_store(self, engine: Engine) -> None:
        _step(engine, _REVISION, "upgrade")

        _insertar(engine, "ml")
        assert (1, "ml", None) in _filas(engine)
        with pytest.raises(IntegrityError):
            _insertar(engine, "ml")
        with pytest.raises(IntegrityError):
            _insertar(engine, "ml", 57997)

    def test_it_is_idempotent(self, engine: Engine) -> None:
        _step(engine, _REVISION, "upgrade")
        _step(engine, _REVISION, "upgrade")

        _insertar(engine, "ml")


@pytest.mark.postgres
class TestDowngrade:
    def test_refused_while_an_ml_row_exists(self, engine: Engine) -> None:
        _step(engine, _REVISION, "upgrade")
        _insertar(engine, "ml")

        with pytest.raises((InternalError, ProgrammingError), match="refused"):
            _step(engine, _REVISION, "downgrade")
        assert (1, "ml", None) in _filas(engine)

    def test_without_ml_rows_it_restores_the_narrower_checks(self, engine: Engine) -> None:
        _step(engine, _REVISION, "upgrade")

        _step(engine, _REVISION, "downgrade")

        with pytest.raises(IntegrityError):
            _insertar(engine, "ml")
