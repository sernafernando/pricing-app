"""Migration `20270217_supplier_order_reception` on a real Postgres, over the ones it needs: same tables as the models,
and going back is refused while something is received."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, inspect, text

from app.models.supplier_order import SupplierOrder, SupplierOrderReceipt, SupplierOrderTrash
from app.models.trial_product import FIRST_TRIAL_ITEM
from tests.conftest import _PRISTINE_PG_COLUMN_TYPES
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture
from tests.migrations.test_migration_20270216_supplier_orders_postgres import GOOD, LINE, ORDER

RECEIPT = "INSERT INTO supplier_order_receipts (line_id, step, quantity, user_id) VALUES "


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    def step(revision: str, way: str) -> None:
        monkeypatch.setattr(base, "_REVISION", revision)
        base._step(engine, way)

    def run(sql: str) -> None:
        with engine.begin() as conn:
            conn.execute(text(sql))

    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE empresas (id serial PRIMARY KEY); INSERT INTO empresas VALUES (1);"
            "CREATE TABLE trial_products (item_id int PRIMARY KEY);"
            f"INSERT INTO trial_products VALUES ({FIRST_TRIAL_ITEM})"
        )
    step("20270216_supplier_orders", "upgrade")
    run(ORDER + GOOD)
    run(LINE + f"(1, {FIRST_TRIAL_ITEM}, 'A', 'A', 21, 1, 1, 100, 100)")
    step("20270217_supplier_order_reception", "upgrade")

    schema = inspect(engine)
    for model in (SupplierOrder, SupplierOrderReceipt, SupplierOrderTrash):
        table = model.__table__
        types = {c: _PRISTINE_PG_COLUMN_TYPES.get(c, c.type) for c in table.columns}  # conftest changes them for SQLite
        assert {
            c["name"]: (c["type"].compile(engine.dialect), c["nullable"]) for c in schema.get_columns(table.name)
        } == {c.name: (kind.compile(engine.dialect), c.nullable) for c, kind in types.items()}
        assert {i["name"] for i in schema.get_indexes(table.name) if not i.get("duplicates_constraint")} == {
            i.name for i in table.indexes
        }
        assert {c["name"] for c in schema.get_check_constraints(table.name)} == {
            c.name for c in table.constraints if c.name and str(c.name).startswith("ck_")
        }

    for wrong in (
        "UPDATE supplier_orders SET reception = 'recibido'",  # a draft
        "UPDATE supplier_orders SET status = 'aprobado', reception = 'cualquiera'",
        RECEIPT + "(1, 'arrival', 0, 1)",
        RECEIPT + "(1, 'other', 1, 1)",
        RECEIPT + "(2, 'count', 1, 1)",  # a line that isn't
    ):
        with pytest.raises(exc.IntegrityError):
            run(wrong)

    run("UPDATE supplier_orders SET status = 'en_cuenta_corriente'")
    with pytest.raises(exc.IntegrityError):
        step("20270217_supplier_order_reception", "downgrade")
    run("UPDATE supplier_orders SET status = 'aprobado', reception = 'recibido'")
    with pytest.raises(exc.DBAPIError, match="something received"):
        step("20270217_supplier_order_reception", "downgrade")
    run("UPDATE supplier_orders SET reception = NULL")
    run(RECEIPT + "(1, 'arrival', 1, 1)")
    with pytest.raises(exc.IntegrityError):
        run("DELETE FROM supplier_orders")  # what arrived is not lost with it
    with pytest.raises(exc.DBAPIError, match="something received"):
        step("20270217_supplier_order_reception", "downgrade")
    run("DELETE FROM supplier_order_receipts")
    run(
        "INSERT INTO supplier_order_trash (number, status, reason, snapshot, deleted_by_id) "
        "VALUES ('N-01-2026-00009', 'borrador', 'Repetido', '{}', 1)"
    )
    with pytest.raises(exc.DBAPIError, match="in the trash"):
        step("20270217_supplier_order_reception", "downgrade")  # it is all that is left of that order
    run("DELETE FROM supplier_order_trash")
    step("20270217_supplier_order_reception", "downgrade")
    schema = inspect(engine)
    assert not {"supplier_order_receipts", "supplier_order_trash"} & set(schema.get_table_names())
    assert "reception" not in {c["name"] for c in schema.get_columns("supplier_orders")}
