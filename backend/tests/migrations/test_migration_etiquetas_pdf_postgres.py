"""Migration `20270150_etiquetas_pdf` on a real Postgres: the table of the stored ML PDFs of the comercial Flex labels,
its defaults, its state check, the cascade with the print log, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270150_etiquetas_pdf"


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
    schema = f"etq_pdf_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE usuarios (id serial PRIMARY KEY); INSERT INTO usuarios (id) VALUES (1);"
                "CREATE TABLE preparacion_impresiones (id uuid PRIMARY KEY);"
            )
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270153_clientes_editar_permiso"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_creates_the_table_with_its_defaults_and_cascade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        impresion = conn.execute(
            text("INSERT INTO preparacion_impresiones VALUES (gen_random_uuid()) RETURNING id")
        ).scalar()
        fila = conn.execute(
            text(
                "INSERT INTO etiquetas_pdf (id, impresion_id, usuario_id, shipment_ids) "
                "VALUES (gen_random_uuid(), :i, 1, '[\"301\"]'::jsonb) "
                "RETURNING estado, intentos, faltantes, proximo_intento_at IS NOT NULL"
            ),
            {"i": impresion},
        ).one()
        assert tuple(fila) == ("pendiente", 0, [], True)
        conn.execute(text("DELETE FROM preparacion_impresiones WHERE id = :i"), {"i": impresion})
        assert conn.execute(text("SELECT count(*) FROM etiquetas_pdf")).scalar() == 0
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text("INSERT INTO etiquetas_pdf (id, shipment_ids, estado) VALUES (gen_random_uuid(), '[]'::jsonb, 'otro')")
        )


@pytest.mark.postgres
def test_downgrade_drops_it(engine) -> None:
    _step(engine, "upgrade")
    _step(engine, "downgrade")
    assert "etiquetas_pdf" not in inspect(engine).get_table_names()
