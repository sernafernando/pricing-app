"""Migration `20270192_cliente_correcciones` on a real Postgres: the same table as the model, one correction in force per
customer and field, only the fields Clientes edits, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, exc, text

import app.models  # noqa: F401 - every table the metadata refers to
from app.models.cliente_correccion import CAMPOS_EDITABLES, ClienteCorreccion
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.migrations.test_migration_mail_buzones_postgres import _DDL, _VERSIONS

_REVISION = "20270192_cliente_correcciones"
_INSERT = "INSERT INTO cliente_correcciones (cust_id, campo, reemplazada_el) VALUES "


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
    schema = f"cli_corr_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(_DDL)
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.connect() as conn:
        # Only this table: `usuarios` is a stub here.
        solo_esta = {"include_object": lambda obj, name, tipo, *_: tipo != "table" or name == "cliente_correcciones"}
        contexto = MigrationContext.configure(conn, opts=solo_esta)
        assert compare_metadata(contexto, ClienteCorreccion.metadata) == []
    with engine.begin() as conn:
        for campo in CAMPOS_EDITABLES:
            conn.execute(text(_INSERT + f"(100, '{campo}', NULL)"))
        # The replaced ones pile up; another customer has its own.
        conn.execute(text(_INSERT + "(100, 'cust_city', now()), (100, 'cust_city', now()), (101, 'cust_city', NULL)"))
    for fila in ("(100, 'cust_city', NULL)", "(100, 'cust_taxnumber', NULL)"):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(_INSERT + fila))
    with engine.begin() as conn:
        conn.execute(text("UPDATE cliente_correcciones SET editado_por = 1"))
        conn.execute(text("DELETE FROM usuarios WHERE id = 1"))
        assert conn.execute(text("SELECT count(*), count(editado_por) FROM cliente_correcciones")).one() == (10, 0)

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('cliente_correcciones')")).scalar() is None
