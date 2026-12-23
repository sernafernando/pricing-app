"""`20261213_whatsapp_vinculos` on Postgres (WAHA stage 1 PR3, owner L13-L19): a chat's link to a customer and its
state (pendiente, vinculado, prospecto, no_cliente; `interno` is derived from the internal numbers list), the list of
internal numbers (one row per phone), the permissions `whatsapp.vincular` and `whatsapp.config` for ADMIN, and a
downgrade that removes it all. Invented data."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.postgres

_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20261213_whatsapp_vinculos.py"
_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
    "CREATE TABLE roles (id INTEGER PRIMARY KEY, codigo VARCHAR(50))",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMP)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (usuario_id INTEGER, permiso_id INTEGER)",
    "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY, chat_key VARCHAR(100) NOT NULL)",
    "INSERT INTO usuarios VALUES (7)",
    "INSERT INTO roles VALUES (1, 'ADMIN'), (2, 'VENTAS')",
    "INSERT INTO whatsapp_chats (id, chat_key) VALUES (1, 'a'), (2, 'b')",
]


def _step(engine, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("migration_whatsapp_vinculos", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine():
    from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"wa_vinculos_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            for statement in _STUBS:
                conn.execute(text(statement))
        _step(eng, "upgrade")
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _run(engine, sql: str, **params) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _rejects(engine, sql: str, **params) -> None:
    with pytest.raises(IntegrityError):
        _run(engine, sql, **params)


def test_chains_on_the_anura_calls_revision():
    """Merge order #2452 -> #2448 -> #2450 -> #2456 -> #2458 -> Anura (#2457) -> this one."""
    spec = importlib.util.spec_from_file_location("migration_whatsapp_vinculos_meta", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("20261213_whatsapp_vinculos", "20261212_anura_llamadas")


def test_its_parent_exists_in_the_tree_and_it_is_on_the_single_head_line():
    """A missing or renamed parent fails here, not at deploy; a stale one would leave two heads. A later migration
    may chain on this one, so it must be on the single head's line, not necessarily the head."""
    script = ScriptDirectory(str(_PATH.parents[1]))
    assert script.get_revision("20261212_anura_llamadas") is not None
    heads = script.get_heads()
    assert len(heads) == 1
    assert "20261213_whatsapp_vinculos" in {r.revision for r in script.walk_revisions("base", heads[0])}


def test_existing_chats_start_pending_and_only_a_linked_one_has_a_customer(engine):
    with engine.connect() as conn:
        assert conn.execute(text("SELECT DISTINCT link_status FROM whatsapp_chats")).scalars().all() == ["pendiente"]
    _run(
        engine,
        "UPDATE whatsapp_chats SET link_status = 'vinculado', cust_id = 100, link_source = 'manual', linked_by = 7, "
        "linked_at = now() WHERE id = 1",
    )
    _run(engine, "UPDATE whatsapp_chats SET link_status = 'prospecto', link_status_note = 'x' WHERE id = 2")
    # A linked chat without a customer, or a customer on a chat that is not linked, is refused.
    _rejects(engine, "UPDATE whatsapp_chats SET link_status = 'vinculado' WHERE id = 2")
    _rejects(engine, "UPDATE whatsapp_chats SET cust_id = 100 WHERE id = 2")
    _rejects(engine, "UPDATE whatsapp_chats SET link_status = 'interno' WHERE id = 2")
    _rejects(engine, "UPDATE whatsapp_chats SET link_source = 'adivinado' WHERE id = 1")


def test_one_row_per_internal_number(engine):
    sql = "INSERT INTO whatsapp_numeros_internos (phone, label, created_by) VALUES (:p, :l, 7)"
    _run(engine, sql, p="1100000001", l="Área uno")
    _rejects(engine, sql, p="1100000001", l="Otra")
    _run(engine, sql, p="1100000002", l="Área dos")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT bool_and(active) FROM whatsapp_numeros_internos")).scalar() is True


def test_permissions_go_to_admin_and_the_downgrade_removes_everything(engine):
    with engine.connect() as conn:
        granted = conn.execute(
            text(
                "SELECT r.codigo, p.codigo, p.categoria FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
                "JOIN permisos p ON p.id = rp.permiso_id ORDER BY p.codigo"
            )
        ).all()
    assert [tuple(g) for g in granted] == [
        ("ADMIN", "whatsapp.config", "whatsapp"),
        ("ADMIN", "whatsapp.vincular", "whatsapp"),
    ]
    _step(engine, "downgrade")
    with engine.connect() as conn:
        tables = {
            r[0] for r in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"))
        }
        columns = set(
            conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
                    "AND table_name = 'whatsapp_chats'"
                )
            ).scalars()
        )
        permisos = conn.execute(text("SELECT count(*) FROM permisos")).scalar()
    assert "whatsapp_numeros_internos" not in tables
    assert columns == {"id", "chat_key"}
    assert permisos == 0
