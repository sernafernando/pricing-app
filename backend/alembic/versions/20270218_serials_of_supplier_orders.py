"""Serials of the purchase orders made in Pricing

Revision ID: 20270218_serials_of_supplier_orders
Revises: 20270217_supplier_order_reception
Create Date: 2026-12-29

odoo-roadmap N, section D. Two empty columns in `serial_units`: the new order a unit arrived on, and its line. No row
changes. A unit has one origin: a new order's leaves today's columns empty.
- An order with serials can't be deleted (RESTRICT): without it they would still count as stock.
- Going back is refused while some serial, also one taken out, is of a new order.
- It locks `serial_units`, `supplier_orders` and `supplier_order_lines`; with `lock_timeout = '5s'` it fails fast.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270218_serials_of_supplier_orders"
down_revision: Union[str, None] = "20270217_supplier_order_reception"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "serial_units"
CHECK = "ck_serial_units_origin"
COLUMNS = {"supplier_order_id": "supplier_orders", "supplier_order_line_id": "supplier_order_lines"}


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('serial_units.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('serial_units.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    for column, table in COLUMNS.items():
        op.add_column(
            TABLE, sa.Column(column, sa.BigInteger(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=True)
        )
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])
    op.create_check_constraint(
        CHECK,
        TABLE,
        "(supplier_order_id IS NULL) = (supplier_order_line_id IS NULL) AND (supplier_order_id IS NULL OR "
        "(pedido_id IS NULL AND oc_comp_id IS NULL AND oc_bra_id IS NULL AND oc_poh_id IS NULL AND pod_id IS NULL))",
    )
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.execute(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM {TABLE} WHERE supplier_order_id IS NOT NULL) THEN "
        "RAISE EXCEPTION 'There are serials of new purchase orders'; END IF; END $$"
    )
    op.drop_constraint(CHECK, TABLE, type_="check")
    for column in COLUMNS:
        op.drop_column(TABLE, column)
    _restore_lock_timeout()
