"""What a person changed in a customer and still has to reach Odoo with their own key

Revision ID: 20270225_odoo_customer_edits
Revises: 20270218_serials_of_supplier_orders
Create Date: 2026-12-30

odoo-roadmap N. One new table; nothing that exists changes. Going back deletes the ones that wait: the load of customers
takes them, with the system key. The foreign key locks `usuarios`; with `lock_timeout = '5s'` it fails fast instead of
queueing.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270225_odoo_customer_edits"
down_revision: Union[str, None] = "20270218_serials_of_supplier_orders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "odoo_customer_edits"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('customer_edits.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('customer_edits.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("pricing_cust_id", sa.Integer(), nullable=False),
        sa.Column("field", sa.String(10), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("sender_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.String(300), nullable=True),
        sa.UniqueConstraint("pricing_cust_id", "field", name="uq_odoo_customer_edits_customer_field"),
        sa.CheckConstraint(
            "field IN ('name', 'email', 'phone', 'street', 'city', 'zip')", name="ck_odoo_customer_edits_field"
        ),
    )
    for column in ("sender_id", "next_attempt_at"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.drop_table(TABLE)
    _restore_lock_timeout()
