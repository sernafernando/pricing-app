"""Migration `20261126_combo_componentes_cantidad_negativa` on a real Postgres.

Prod 2026-11-30: a notebook variant's discount component (-1, e.g. NBDTO512 in 4711636592352-1TWH) never reached
`combo_componentes` (CHECK cantidad > 0), so its costo SI summed only the parts that add cost. A component may now be
negative; zero is still refused. The schema the models create is what this upgrade leaves."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from app.models.combo_componente import ComboComponente
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20261126_combo_componentes_cantidad_negativa"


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
    """A throwaway schema (first on `search_path`) with `combo_componentes` as the model declares it."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"combo_neg_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            ComboComponente.__table__.create(bind=conn)
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _checks(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'combo_componentes'::regclass AND contype = 'c'"
            )
        ).all()
    return {name: definicion for name, definicion in rows}


def _insert(engine: Engine, componente: int, cantidad: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (1, :k, :q)"),
            {"k": componente, "q": cantidad},
        )


def test_revises_the_current_head() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20261126_notificacion_suscripciones")


@pytest.mark.postgres
def test_upgrade_leaves_exactly_the_models_check_and_is_idempotent(engine: Engine) -> None:
    del_modelo = _checks(engine)
    assert list(del_modelo) == ["ck_combo_componentes_cantidad_no_cero"]

    _step(engine, "downgrade")
    assert list(_checks(engine)) == ["ck_combo_componentes_cantidad_positiva"]
    _step(engine, "upgrade")
    _step(engine, "upgrade")

    assert _checks(engine) == del_modelo


@pytest.mark.postgres
def test_a_negative_quantity_is_stored_and_zero_is_refused(engine: Engine) -> None:
    _insert(engine, 2, "-1")
    with pytest.raises(IntegrityError):
        _insert(engine, 3, "0")


@pytest.mark.postgres
def test_downgrade_deletes_only_the_negative_rows_and_refuses_them_again(engine: Engine) -> None:
    _insert(engine, 2, "1")
    _insert(engine, 3, "-1")

    _step(engine, "downgrade")

    with engine.connect() as conn:
        rows = conn.execute(text("SELECT componente_item_id, cantidad FROM combo_componentes")).all()
    assert [(k, float(q)) for k, q in rows] == [(2, 1.0)]
    with pytest.raises(IntegrityError):
        _insert(engine, 4, "-1")
