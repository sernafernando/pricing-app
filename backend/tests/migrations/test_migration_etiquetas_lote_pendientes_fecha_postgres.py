"""Migration `20270141_etiquetas_lote_pendientes_fecha` on a real Postgres: the print batches of Etiquetas ML get
the list of shipments still waiting for their "¿Para cuándo?" date, empty for the batches already there; the
downgrade drops it."""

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
_REVISION = "20270141_etiquetas_lote_pendientes_fecha"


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
    schema = f"etq_lote_fecha_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE preparacion_impresion_lotes (id uuid PRIMARY KEY, usuario_id integer NOT NULL, "
                "shipment_ids jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), "
                "expira_at timestamptz NOT NULL);"
                "INSERT INTO preparacion_impresion_lotes (id, usuario_id, shipment_ids, expira_at) "
                "VALUES (gen_random_uuid(), 7, '[\"101\"]'::jsonb, now() + interval '15 minutes');"
            )
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270140_compras_sobrantes_permiso"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_adds_the_pending_list_empty_and_downgrade_drops_it(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT pendientes_fecha FROM preparacion_impresion_lotes")).scalar() == []
        conn.execute(
            text(
                "INSERT INTO preparacion_impresion_lotes (id, usuario_id, shipment_ids, pendientes_fecha, expira_at) "
                "VALUES (gen_random_uuid(), 7, '[\"102\"]'::jsonb, '[\"102\"]'::jsonb, now())"
            )
        )
        nullable = conn.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = 'preparacion_impresion_lotes' AND column_name = 'pendientes_fecha' "
                "AND table_schema = current_schema()"
            )
        ).scalar()
        assert nullable == "NO"

    _step(engine, "downgrade")
    with engine.begin() as conn:
        columnas = conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'preparacion_impresion_lotes' AND table_schema = current_schema()"
            )
        ).scalars()
        assert "pendientes_fecha" not in set(columnas)
        assert conn.execute(text("SELECT count(*) FROM preparacion_impresion_lotes")).scalar() == 2
