"""Migration `20270196_sale_shipments` on a real Postgres: the columns are the models', the shipments that are there stay
as they are, a sale with a shipment is not deleted, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, Engine, ForeignKey, Index, Integer, MetaData, Table, create_engine, exc, text

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_audit import EtiquetaEnvioAudit
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270196_sale_shipments.py"
_COLUMN = "sale_order_id"


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip("PostgreSQL not reachable")
    schema = f"sale_ship_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            for table in ("ventas_pedidos", "etiquetas_envio", "etiquetas_envio_audit"):
                conn.execute(text(f"CREATE TABLE {table} (id int PRIMARY KEY)"))
            conn.execute(text("INSERT INTO ventas_pedidos VALUES (41)"))
            conn.execute(text("INSERT INTO etiquetas_envio VALUES (1), (2)"))
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _models() -> MetaData:
    """The two tables with only their key and the new column, as the models have it."""
    metadata = MetaData()
    Table("ventas_pedidos", metadata, Column("id", Integer, primary_key=True))
    for model in (EtiquetaEnvio, EtiquetaEnvioAudit):
        own = model.__table__
        keys = [ForeignKey(fk.target_fullname, ondelete=fk.ondelete) for fk in own.c[_COLUMN].foreign_keys]
        column = Column(_COLUMN, own.c[_COLUMN].type, *keys, nullable=own.c[_COLUMN].nullable)
        table = Table(own.name, metadata, Column("id", Integer, primary_key=True), column)
        for index in own.indexes:
            if [c.name for c in index.columns] == [_COLUMN]:
                where = index.dialect_options["postgresql"]["where"]
                Index(index.name, table.c[_COLUMN], postgresql_where=where)
    return metadata


def test_upgrade_and_downgrade(engine: Engine) -> None:
    _step(engine, "upgrade")
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), _models()) == []
        assert conn.execute(text(f"SELECT count(*) FROM etiquetas_envio WHERE {_COLUMN} IS NULL")).scalar() == 2
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE etiquetas_envio SET {_COLUMN} = 41 WHERE id = 1"))
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(text("DELETE FROM ventas_pedidos"))
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), _models()) != []
        assert conn.execute(text("SELECT count(*) FROM etiquetas_envio")).scalar() == 2
