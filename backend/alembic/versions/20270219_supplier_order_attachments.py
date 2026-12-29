"""Files of the purchase orders made in Pricing

Revision ID: 20270219_supplier_order_attachments
Revises: 20270220_sell_in_invoice_item_amounts
Create Date: 2026-12-29

odoo-roadmap N. One new table; `compras_adjuntos`, today's, is not touched. The files are on disk, so an order with
files can't be deleted without deleting them first (RESTRICT). Going back deletes the rows; the test files stay on disk.
The foreign keys lock `supplier_orders` and `usuarios`; with `lock_timeout = '5s'` it fails fast instead of queueing.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270219_supplier_order_attachments"
down_revision: Union[str, None] = "20270220_sell_in_invoice_item_amounts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "supplier_order_attachments"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('supplier_orders.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('supplier_orders.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "order_id", sa.BigInteger(), sa.ForeignKey("supplier_orders.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.Column("uploaded_by_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "kind IN ('factura', 'presupuesto', 'comprobante', 'otro')", name="ck_supplier_order_attachments_kind"
        ),
    )
    for column in ("order_id", "path", "uploaded_by_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.drop_table(TABLE)
    _restore_lock_timeout()
