"""Migration `20261210_whatsapp_messages`: the WAHA stage 1 storage, additive and reversible.

Runs the migration's own upgrade/downgrade inside a throwaway schema of the Postgres test DB. The models must match
the tables column for column, a message is stored once per WAHA id, a chat once per (phone, counterpart), and the
shared sales phone is seeded.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone

pytestmark = pytest.mark.postgres

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_REVISION = "20261210_whatsapp_messages"
_MIGRATION = _BACKEND_ROOT / "alembic" / "versions" / f"{_REVISION}.py"
_MODELS = {m.__tablename__: m for m in (WhatsappPhone, WhatsappChat, WhatsappMessage)}


def _migration():
    spec = importlib.util.spec_from_file_location("whatsapp_messages_migration", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def engine():
    from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"wamig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _run(engine, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    migration = _migration()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(migration, step)()


def _tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _message(waha_id: str, chat_id: int, phone_id: int) -> str:
    return (
        "INSERT INTO whatsapp_messages (waha_id, phone_id, chat_id, from_me, ts)"
        f" VALUES ('{waha_id}', {phone_id}, {chat_id}, false, now())"
    )


def _chat(engine) -> tuple[int, int]:
    with engine.begin() as conn:
        phone_id = conn.execute(text("SELECT id FROM whatsapp_phones")).scalar_one()
        chat_id = conn.execute(
            text(
                "INSERT INTO whatsapp_chats (phone_id, chat_key, jid, is_group)"
                " VALUES (:p, '5491100000123', '100000000000351@lid', false) RETURNING id"
            ),
            {"p": phone_id},
        ).scalar_one()
    return phone_id, chat_id


def test_it_chains_on_the_previous_head_of_its_merge_order() -> None:
    """Merge order #2445 -> #2447 -> #2452 -> #2448: it hangs from #2452's revision, never from a second head."""
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (
        _REVISION,
        "20261210_combo_componentes_historial",
    )


# Columns a later migration adds to these tables (20261213_whatsapp_vinculos: a chat's customer link and state).
_ADDED_LATER = {
    # 20270115_whatsapp_familiares, 20270200_wa_line_number
    "whatsapp_phones": {
        "owner_usuario_id",
        "owner_asignado_por",
        "numero",
        "vinculando_usuario_id",
        "vinculando_desde",
        "vinculando_qr_at",
        "vinculando_qr_usuario_id",
    },
    # 20270169_whatsapp_adjuntos_citas, 20270179_wa_message_receipts, 20270206_wa_contact_cards
    "whatsapp_messages": {"reply_to_body", "delivered_at", "read_at", "contactos"},
    "whatsapp_chats": {
        "cust_id",
        "link_source",
        "linked_by",
        "linked_at",
        "link_status",
        "link_status_by",
        "link_status_at",
        "link_status_note",
    },
}


def test_upgrade_creates_the_three_tables_matching_the_models(engine) -> None:
    _run(engine, "upgrade")
    assert set(_MODELS) <= _tables(engine)
    for table, model in _MODELS.items():
        db_columns = {c["name"]: c for c in inspect(engine).get_columns(table)}
        later = _ADDED_LATER.get(table, set())
        model_columns = {c.name: c for c in model.__table__.columns if c.name not in later}
        assert set(db_columns) == set(model_columns), table
        for name, column in model_columns.items():
            assert db_columns[name]["nullable"] == (column.nullable and not column.primary_key), f"{table}.{name}"


def test_upgrade_seeds_the_shared_sales_phone_active_without_a_vendedor(engine) -> None:
    _run(engine, "upgrade")
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT session, label, sm_id, active FROM whatsapp_phones")).all()
    assert rows == [("Ventas_General", "General", None, True)]


def test_a_message_is_stored_once_per_waha_id(engine) -> None:
    _run(engine, "upgrade")
    phone_id, chat_id = _chat(engine)
    with engine.begin() as conn:
        conn.execute(text(_message("false_100000000000351@lid_3EB0A1", chat_id, phone_id)))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text(_message("false_100000000000351@lid_3EB0A1", chat_id, phone_id)))
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM whatsapp_messages")).scalar_one() == 1


def test_a_message_without_a_waha_id_is_refused(engine) -> None:
    _run(engine, "upgrade")
    phone_id, chat_id = _chat(engine)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO whatsapp_messages (waha_id, phone_id, chat_id, from_me, ts)"
                f" VALUES (NULL, {phone_id}, {chat_id}, false, now())"
            )
        )


def test_a_chat_is_stored_once_per_phone_and_counterpart(engine) -> None:
    _run(engine, "upgrade")
    phone_id, _ = _chat(engine)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO whatsapp_chats (phone_id, chat_key, jid, is_group)"
                " VALUES (:p, '5491100000123', '5491100000123@c.us', false)"
            ),
            {"p": phone_id},
        )


def test_downgrade_drops_the_three_tables_and_leaves_the_rest(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE tb_customer (cust_id integer PRIMARY KEY)"))
    _run(engine, "upgrade")
    _run(engine, "downgrade")
    assert not set(_MODELS) & _tables(engine)
    assert "tb_customer" in _tables(engine)


def test_upgrade_downgrade_upgrade_is_repeatable(engine) -> None:
    _run(engine, "upgrade")
    _run(engine, "downgrade")
    _run(engine, "upgrade")
    assert set(_MODELS) <= _tables(engine)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM whatsapp_phones")).scalar_one() == 1
