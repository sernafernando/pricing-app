"""Migration `20270139_etiquetas_lotes_impresion` on a real Postgres: the print batches table of Etiquetas ML, its
user FK (cascade) and expiry index; the downgrade drops it."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270139_etiquetas_lotes_impresion"


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", os.path.join(_VERSIONS, f"{_REVISION}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"etq_lotes_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE usuarios (id serial PRIMARY KEY); INSERT INTO usuarios (id) VALUES (7);")
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270138_anura_internos"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_creates_the_batches_and_downgrade_drops_them(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO preparacion_impresion_lotes (id, usuario_id, shipment_ids, expira_at) "
                "VALUES (gen_random_uuid(), 7, '[\"101\"]'::jsonb, now() + interval '15 minutes')"
            )
        )
        indexes = conn.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'preparacion_impresion_lotes'")
        ).scalars()
        assert "ix_preparacion_impresion_lotes_expira_at" in set(indexes)
        # The batches go with their user.
        conn.execute(text("DELETE FROM usuarios WHERE id = 7"))
        assert conn.execute(text("SELECT count(*) FROM preparacion_impresion_lotes")).scalar() == 0

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('preparacion_impresion_lotes')")).scalar() is None
