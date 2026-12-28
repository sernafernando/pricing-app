"""`20270199_etiqueta_copias` on a real Postgres: the table as the model says, 7 days for the existing row, and back."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Iterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.exc import IntegrityError

from app.models.preparacion_etiqueta_copia import PreparacionEtiquetaCopia
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270199_etiqueta_copias.py"
_TABLE = "preparacion_etiqueta_copias"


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
    schema = f"etq_copias_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE preparacion_etiquetas_config (id int PRIMARY KEY)"))
            conn.execute(text("INSERT INTO preparacion_etiquetas_config VALUES (1)"))
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_upgrade_and_downgrade(engine: Engine) -> None:
    _step(engine, "upgrade")
    metadata = MetaData()
    PreparacionEtiquetaCopia.__table__.to_metadata(metadata)
    with engine.connect() as conn:
        opts = {"compare_type": True, "include_object": lambda _, name, kind, *__: kind != "table" or name == _TABLE}
        assert compare_metadata(MigrationContext.configure(conn, opts=opts), metadata) == []
        assert conn.execute(text("SELECT dias_copia FROM preparacion_etiquetas_config")).scalar() == 7
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("UPDATE preparacion_etiquetas_config SET dias_copia = 0"))
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text(f"SELECT to_regclass('{_TABLE}')")).scalar() is None
        assert list(conn.execute(text("SELECT * FROM preparacion_etiquetas_config"))) == [(1,)]
