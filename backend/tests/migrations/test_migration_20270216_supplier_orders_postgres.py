"""Migration `20270216_supplier_orders` on a real Postgres: same tables as the models, only test suppliers and products,
and out again."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, inspect, text

from app.models.supplier_order import SupplierOrder, SupplierOrderEvent, SupplierOrderLine, TrialSupplier
from app.models.trial_product import FIRST_TRIAL_ITEM
from tests.conftest import _PRISTINE_PG_COLUMN_TYPES
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture

MODELS = (TrialSupplier, SupplierOrder, SupplierOrderLine, SupplierOrderEvent)
# Of `20270217_supplier_order_reception`, that has its own test.
LATER = {"reception", "responsible_id", "missing_resolved_at"}
LATER |= {"ix_supplier_orders_responsible_id", "ck_supplier_orders_reception"}
ORDER = (
    "INSERT INTO supplier_orders (number, company_id, supplier_id, currency, exchange_rate, net, vat, total, "
    "created_by_id, corrects_id) VALUES "
)
GOOD = f"('N-1', 1, {FIRST_TRIAL_ITEM}, 'USD', 1450, 100, 21, 121, 1, NULL)"
LINE = (
    "INSERT INTO supplier_order_lines (order_id, item_id, code, name, vat_rate, warehouse_id, quantity, unit_cost, net) "
    "VALUES "
)


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE empresas (id serial PRIMARY KEY); INSERT INTO empresas VALUES (1);"
            "CREATE TABLE trial_products (item_id int PRIMARY KEY);"
            f"INSERT INTO trial_products VALUES ({FIRST_TRIAL_ITEM})"
        )
    monkeypatch.setattr(base, "_REVISION", "20270216_supplier_orders")
    base._step(engine, "upgrade")
    schema = inspect(engine)
    for model in MODELS:
        table = model.__table__
        columns = {
            c["name"]: (c["type"].compile(engine.dialect), c["nullable"]) for c in schema.get_columns(table.name)
        }
        types = {c: _PRISTINE_PG_COLUMN_TYPES.get(c, c.type) for c in table.columns}  # conftest changes them for SQLite
        assert columns == {
            c.name: (kind.compile(engine.dialect), c.nullable) for c, kind in types.items() if c.name not in LATER
        }
        assert {i["name"] for i in schema.get_indexes(table.name) if not i.get("duplicates_constraint")} == {
            i.name for i in table.indexes
        } - LATER
        assert {c["name"] for c in schema.get_check_constraints(table.name)} == {
            c.name for c in table.constraints if c.name and str(c.name).startswith("ck_")
        } - LATER
    with engine.begin() as conn:
        suppliers = conn.execute(text("SELECT id, name, active FROM trial_suppliers ORDER BY id")).all()
        assert [tuple(s) for s in suppliers] == [
            (FIRST_TRIAL_ITEM, "Proveedor de Prueba 1", True),
            (FIRST_TRIAL_ITEM + 1, "Proveedor de Prueba 2", True),
        ]
        conn.execute(text(ORDER + GOOD))
        conn.execute(text(LINE + f"(1, {FIRST_TRIAL_ITEM}, 'A', 'A', 21, 1, 1, 100, 100)"))
        conn.execute(text(ORDER + GOOD.replace("'N-1'", "'N-2'").replace("NULL", "1")))
    for wrong in (
        "INSERT INTO trial_suppliers (id, name) VALUES (5, 'Uno real')",
        ORDER + GOOD,  # the same number
        ORDER + GOOD.replace("'N-1'", "'N-3'").replace("NULL", "1"),  # corrected twice
        ORDER + GOOD.replace("'N-1'", "'N-4'").replace(str(FIRST_TRIAL_ITEM), "5"),  # a real supplier
        ORDER + GOOD.replace("'N-1'", "'N-5'").replace("121", "120"),
        ORDER + GOOD.replace("'N-1'", "'N-6'").replace("'USD'", "'ARS'"),  # pesos with a rate
        LINE + "(1, 7001, 'A', 'A', 21, 1, 1, 100, 100)",  # a real product
        LINE + f"(1, {FIRST_TRIAL_ITEM}, 'A', 'A', 21, 1, 0, 100, 0)",
        "UPDATE supplier_orders SET status = 'pagado'",
    ):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(wrong))
    base._step(engine, "downgrade")
    with engine.connect() as conn:
        for model in MODELS:
            assert conn.execute(text(f"SELECT to_regclass('{model.__tablename__}')")).scalar() is None
