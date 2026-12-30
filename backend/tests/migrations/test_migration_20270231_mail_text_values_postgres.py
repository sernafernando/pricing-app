"""Migration `20270231_mail_text_values` on a real Postgres: the same tables as the models, a value saved twice for an
address, and a clean downgrade."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.models.mail_template import MailTemplateVariable
from app.models.text_variable import TextVariableMailValue
from app.models.usuario import Usuario
from app.services import text_variables
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture

TABLES = (TextVariableMailValue.__table__, MailTemplateVariable.__table__)


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(base, "_REVISION", "20270231_mail_text_values")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE text_variables (id serial PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE mail_templates (id serial PRIMARY KEY)"))
        conn.execute(text("INSERT INTO text_variables DEFAULT VALUES"))
    base._step(engine, "upgrade")

    found = inspect(engine)
    for table in TABLES:
        columns = {c["name"]: c["nullable"] for c in found.get_columns(table.name)}
        assert columns == {c.name: c.nullable for c in table.columns}
        assert {i["name"] for i in found.get_indexes(table.name)} == {i.name for i in table.indexes}

    user, address = Usuario(id=1), "laura@example.org"
    with Session(engine) as db:
        for value in ("Uno", "Dos"):
            text_variables.set_mail_value(db, user, address, None, value)
            text_variables.set_mail_value(db, user, address, 1, f"{value} v")
        assert text_variables.mail_values(db, address, [1]) == ("Dos", {1: "Dos v"})
        text_variables.set_mail_value(db, user, address, None, None)
        assert text_variables.mail_values(db, address, [1]) == (None, {1: "Dos v"})
        assert text_variables.mail_values(db, "otra@example.org", [1]) == (None, {})

    base._step(engine, "downgrade")
    with engine.connect() as conn:
        for table in TABLES:
            assert conn.execute(text(f"SELECT to_regclass('{table.name}')")).scalar() is None
