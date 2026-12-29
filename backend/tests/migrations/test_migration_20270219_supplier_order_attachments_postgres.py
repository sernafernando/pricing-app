"""Migration `20270219_supplier_order_attachments` on a real Postgres: same table as the model, and out again."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, inspect, text

from app.models.supplier_order import SupplierOrderAttachment
from tests.conftest import _PRISTINE_PG_COLUMN_TYPES
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture

INSERT = "INSERT INTO supplier_order_attachments (order_id, name, path, mime_type, size, kind) VALUES "


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE supplier_orders (id bigserial PRIMARY KEY); INSERT INTO supplier_orders VALUES (1)"
        )
    monkeypatch.setattr(base, "_REVISION", "20270219_supplier_order_attachments")
    base._step(engine, "upgrade")
    table = SupplierOrderAttachment.__table__
    schema = inspect(engine)
    types = {c: _PRISTINE_PG_COLUMN_TYPES.get(c, c.type) for c in table.columns}  # conftest changes them for SQLite
    assert {c["name"]: (c["type"].compile(engine.dialect), c["nullable"]) for c in schema.get_columns(table.name)} == {
        c.name: (kind.compile(engine.dialect), c.nullable) for c, kind in types.items()
    }
    assert {i["name"] for i in schema.get_indexes(table.name)} == {i.name for i in table.indexes}
    with engine.begin() as conn:
        conn.execute(text(INSERT + "(1, 'a.pdf', 'x/a.pdf', 'application/pdf', 10, NULL)"))
    for wrong in (
        INSERT + "(2, 'a.pdf', 'x', 'application/pdf', 10, NULL)",  # an order that isn't
        INSERT + "(1, 'a.pdf', 'x', 'application/pdf', 10, 'cualquiera')",
        "DELETE FROM supplier_orders",  # its files would stay on disk with nobody to delete them
    ):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(wrong))
    base._step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('supplier_order_attachments')")).scalar() is None
