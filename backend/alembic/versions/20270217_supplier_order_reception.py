"""Receiving the purchase orders made in Pricing, and their trash

Revision ID: 20270217_supplier_order_reception
Revises: 20270219_supplier_order_attachments
Create Date: 2026-12-29

odoo-roadmap N, PR 4. Three columns in `supplier_orders`, the state "en_cuenta_corriente", and two new tables. Today's
Compras and its reception are not touched, and nothing of money is added.
- Going back is refused while an order is on account or received: the older code doesn't know those states.
- With `lock_timeout = '5s'` it fails fast instead of queueing.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270217_supplier_order_reception"
down_revision: Union[str, None] = "20270219_supplier_order_attachments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATES = "'borrador', 'pendiente_aprobacion', 'aprobado', 'rechazado', 'cancelado'"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('supplier_orders.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('supplier_orders.lock_timeout_previous'), true)")


def _states(states: str) -> None:
    op.drop_constraint("ck_supplier_orders_status", "supplier_orders", type_="check")
    op.create_check_constraint("ck_supplier_orders_status", "supplier_orders", f"status IN ({states})")


def _user(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=nullable)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    _set_lock_timeout()
    _states(f"{STATES}, 'en_cuenta_corriente'")
    op.add_column("supplier_orders", sa.Column("reception", sa.String(16), nullable=True))
    op.add_column("supplier_orders", _user("responsible_id", nullable=True))
    op.add_column("supplier_orders", sa.Column("missing_resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_supplier_orders_reception",
        "supplier_orders",
        "reception IN ('recibido', 'con_faltantes', 'controlado') AND status IN ('aprobado', 'en_cuenta_corriente')"
        " OR reception IS NULL",
    )
    op.create_index("ix_supplier_orders_responsible_id", "supplier_orders", ["responsible_id"])
    op.create_table(
        "supplier_order_receipts",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "line_id", sa.BigInteger(), sa.ForeignKey("supplier_order_lines.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("step", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        _user("user_id"),
        _created_at(),
        sa.CheckConstraint("step IN ('arrival', 'count')", name="ck_supplier_order_receipts_step"),
        sa.CheckConstraint("quantity > 0", name="ck_supplier_order_receipts_quantity"),
    )
    op.create_table(
        "supplier_order_trash",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("number", sa.String(32), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        _user("deleted_by_id"),
        _created_at(),
    )
    for table, column in (
        ("supplier_order_receipts", "line_id"),
        ("supplier_order_receipts", "user_id"),
        ("supplier_order_trash", "deleted_by_id"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column])
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    _states(STATES)  # first: with an order on account it stops here, and nothing is lost
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM supplier_order_receipts) OR "
        "EXISTS (SELECT 1 FROM supplier_orders WHERE reception IS NOT NULL) THEN "
        "RAISE EXCEPTION 'There are orders with something received'; END IF; "
        "IF EXISTS (SELECT 1 FROM supplier_order_trash) THEN "
        "RAISE EXCEPTION 'There are deleted orders in the trash'; END IF; END $$"
    )
    op.drop_table("supplier_order_trash")
    op.drop_table("supplier_order_receipts")
    for column in ("missing_resolved_at", "responsible_id", "reception"):
        op.drop_column("supplier_orders", column)
    _restore_lock_timeout()
