"""Migration `20270227_whatsapp_quick_replies` on a real Postgres: the same tables as the models, once each where it
must be, the sharing permission only for ADMIN, a value saved twice in a chat, and a clean downgrade."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, inspect, text
from sqlalchemy.orm import Session

from app.models.text_variable import TextUserName, TextVariable, TextVariableAssignment, TextVariableChatValue
from app.models.usuario import Usuario
from app.models.whatsapp_quick_reply import WhatsappQuickReply, WhatsappQuickReplyAssignment, WhatsappQuickReplyVariable
from app.services import text_variables
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture

MODELS = (
    WhatsappQuickReply,
    WhatsappQuickReplyAssignment,
    WhatsappQuickReplyVariable,
    TextVariable,
    TextVariableAssignment,
    TextVariableChatValue,
    TextUserName,
)


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(base, "_REVISION", "20270227_whatsapp_quick_replies")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE whatsapp_chats (id bigserial PRIMARY KEY)"))
        conn.execute(text("INSERT INTO whatsapp_chats DEFAULT VALUES"))
    base._step(engine, "upgrade")

    found = inspect(engine)
    for model in MODELS:
        table = model.__table__
        columns = {c["name"]: c["nullable"] for c in found.get_columns(table.name)}
        assert columns == {c.name: c.nullable for c in table.columns}
        assert {i["name"] for i in found.get_indexes(table.name)} >= {i.name for i in table.indexes}

    with engine.begin() as conn:
        assert conn.execute(text("SELECT codigo FROM permisos")).scalars().all() == ["whatsapp.share_quick_replies"]
        granted = "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id"
        assert conn.execute(text(granted)).scalars().all() == ["ADMIN"]
        assert conn.execute(text("SELECT count(*) FROM usuarios_permisos_override")).scalar() == 0
        conn.execute(
            text("INSERT INTO text_variables (name, name_key, value, created_by) VALUES ('Alias', 'alias', 'a', 1)")
        )
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            text("INSERT INTO text_variables (name, name_key, value, created_by) VALUES ('ALIAS', 'alias', 'b', 1)")
        )

    user = Usuario(id=1)
    with Session(engine) as db:
        for value in ("Uno", "Dos"):
            text_variables.set_chat_value(db, user, 1, None, value)
            text_variables.set_chat_value(db, user, 1, 1, f"{value} v")
            text_variables.set_my_name(db, user, value)
        assert text_variables.chat_values(db, 1, [1]) == ("Dos", {1: "Dos v"})
        assert text_variables.my_name(db, user) == "Dos"
        text_variables.set_chat_value(db, user, 1, None, None)
        assert text_variables.chat_values(db, 1, [1]) == (None, {1: "Dos v"})

    base._step(engine, "downgrade")
    with engine.connect() as conn:
        for model in MODELS:
            assert conn.execute(text(f"SELECT to_regclass('{model.__tablename__}')")).scalar() is None
        assert conn.execute(text("SELECT count(*) FROM permisos")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar() == 0
