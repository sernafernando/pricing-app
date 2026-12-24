"""Migration `20270195_document_message_copies` on a real Postgres: the table is the model's, a deleted message takes its
row, two workers never take the same one, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, Engine, Integer, MetaData, Table, create_engine, text
from sqlalchemy.orm import Session

from app.models.document_message_copy import DocumentMessageCopy
from app.workers.handlers import odoo_messages
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270195_document_message_copies.py"
_TABLE = "document_message_copies"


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
    schema = f"doc_copies_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE document_messages (id int PRIMARY KEY)"))
            conn.execute(text("INSERT INTO document_messages VALUES (7)"))
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_upgrade_and_downgrade(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _step(engine, "upgrade")
    metadata = MetaData()
    Table("document_messages", metadata, Column("id", Integer, primary_key=True))
    DocumentMessageCopy.__table__.to_metadata(metadata)
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={
                "compare_type": True,
                "include_object": lambda _, name, kind, *__: kind != "table" or name == _TABLE,
            },
        )
        assert compare_metadata(context, metadata) == []
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO {_TABLE} (message_id, odoo_move_id) VALUES (7, 91)"))
        row = conn.execute(text(f"SELECT stopped, attempts, next_attempt_at FROM {_TABLE}")).one()
        assert row[:2] == (False, 0)

    @contextmanager
    def session() -> Iterator[Session]:
        with Session(engine) as db, db.begin():
            yield db

    monkeypatch.setattr(odoo_messages, "get_background_db", session)
    start = Barrier(8)

    def take(_: int) -> bool:
        start.wait()
        return odoo_messages._take(7, row.next_attempt_at) is not None

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(take, range(8))) == 1

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM document_messages"))
        assert conn.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar() == 0
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text(f"SELECT to_regclass('{_TABLE}')")).scalar() is None
