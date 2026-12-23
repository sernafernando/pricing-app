"""Migration `20270191_document_messages` on a real Postgres: the tables are the models', the sales that exist get the
first line of their history, that history does not change, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, Engine, Integer, MetaData, Table, create_engine, exc, text

from app.models.document_message import DocumentMessage, DocumentMessageAttachment
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270191_document_messages.py"
_TABLES = ("document_messages", "document_message_attachments")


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
    schema = f"doc_messages_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id serial PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios VALUES (1)"))
            conn.execute(
                text(
                    "CREATE TABLE ventas_pedidos (id int PRIMARY KEY, canal text,"
                    " creado_por_usuario_id int, creado_el timestamptz)"
                )
            )
            conn.execute(
                text("INSERT INTO ventas_pedidos VALUES (7, 'fuera', 1, '2026-12-01T12:00Z'), (8, 'ml', 1, now())")
            )
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_upgrade_and_downgrade(engine: Engine) -> None:
    _step(engine, "upgrade")
    metadata = MetaData()
    Table("usuarios", metadata, Column("id", Integer, primary_key=True))
    for model in (DocumentMessage, DocumentMessageAttachment):
        model.__table__.to_metadata(metadata)
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={
                "compare_type": True,
                "include_object": lambda _, name, kind, *__: kind != "table" or name in _TABLES,
            },
        )
        assert compare_metadata(context, metadata) == []
        rows = conn.execute(
            text("SELECT document_kind, document_id, kind, body, author_user_id FROM document_messages")
        )
        assert rows.all() == [("sales_order", 7, "event", "Creó la venta", 1)]
    for change in ("edited_at = now()", "deleted_at = now()", "kind = 'other'"):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(f"UPDATE document_messages SET {change}"))
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert [conn.execute(text(f"SELECT to_regclass('{t}')")).scalar() for t in _TABLES] == [None, None]
