"""Migration `20270218_serials_of_supplier_orders` on a real Postgres, over the ones it needs: one origin for each unit,
an order with serials stays, and going back is refused while there is one."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, inspect, text

from app.models.serial_unit import SerialUnit
from app.models.trial_product import FIRST_TRIAL_ITEM
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture
from tests.migrations.test_migration_20270216_supplier_orders_postgres import GOOD, LINE, ORDER

UNIT = (
    "INSERT INTO serial_units (item_id, serial, usuario_id, pedido_id, pod_id, supplier_order_id, "
    "supplier_order_line_id) VALUES "
)


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    def step(revision: str, way: str = "upgrade") -> None:
        monkeypatch.setattr(base, "_REVISION", revision)
        base._step(engine, way)

    def run(sql: str) -> None:
        with engine.begin() as conn:
            conn.execute(text(sql))

    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE empresas (id serial PRIMARY KEY); INSERT INTO empresas VALUES (1);"
            "CREATE TABLE trial_products (item_id int PRIMARY KEY);"
            f"INSERT INTO trial_products VALUES ({FIRST_TRIAL_ITEM});"
            "CREATE TABLE pedidos_compra (id bigint PRIMARY KEY); INSERT INTO pedidos_compra VALUES (1);"
            "CREATE TABLE operadores (id int PRIMARY KEY)"
        )
    step("20270207_serial_units")
    run("INSERT INTO serial_units (item_id, serial, usuario_id, pedido_id, pod_id) VALUES (1, 'OLD', 1, 1, 7)")
    step("20270216_supplier_orders")
    step("20270219_supplier_order_attachments")
    step("20270217_supplier_order_reception")
    run(ORDER + GOOD)
    run(LINE + f"(1, {FIRST_TRIAL_ITEM}, 'A', 'A', 21, 1, 1, 100, 100)")
    step("20270218_serials_of_supplier_orders")

    schema = inspect(engine)
    mine = {"supplier_order_id", "supplier_order_line_id"}
    assert {c["name"] for c in schema.get_columns("serial_units") if c["nullable"]} >= mine
    assert {i["name"] for i in schema.get_indexes("serial_units")} == {i.name for i in SerialUnit.__table__.indexes}
    assert {k["constrained_columns"][0]: k["options"] for k in schema.get_foreign_keys("serial_units")}.items() >= {
        one: {"ondelete": "RESTRICT"} for one in mine
    }.items()

    for wrong in (
        "(1, 'X', 1, 1, 7, 1, 1)",  # of both
        "(1, 'X', 1, NULL, 7, 1, 1)",
        "(1, 'X', 1, NULL, NULL, 1, NULL)",  # an order without its line
        "(1, 'X', 1, NULL, NULL, NULL, 1)",
        "(1, 'X', 1, NULL, NULL, 2, 1)",  # an order that isn't
    ):
        with pytest.raises(exc.IntegrityError):
            run(UNIT + wrong)
    run(UNIT + "(1, 'NEW', 1, NULL, NULL, 1, 1)")
    with pytest.raises(exc.IntegrityError):
        run("DELETE FROM supplier_orders")
    with pytest.raises(exc.DBAPIError, match="serials of new purchase orders"):
        step("20270218_serials_of_supplier_orders", "downgrade")
    run("DELETE FROM serial_units WHERE serial = 'NEW'")
    step("20270218_serials_of_supplier_orders", "downgrade")
    assert not mine & {c["name"] for c in inspect(engine).get_columns("serial_units")}
    with engine.begin() as conn:
        assert conn.execute(text("SELECT serial, pedido_id, pod_id FROM serial_units")).all() == [("OLD", 1, 7)]
