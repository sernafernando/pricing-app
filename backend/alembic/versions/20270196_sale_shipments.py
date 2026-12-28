"""sale_shipments: the shipment of a venta por fuera

Revision ID: 20270196_sale_shipments
Revises: 20270195_document_message_copies
Create Date: 2026-12-28

`etiquetas_envio.sale_order_id`: the sale a shipment was loaded from. Empty in every existing row, so adding it, its
foreign key and its partial index does not rewrite the table. The same column, without the key, in the copy that is kept
of a deleted shipment. The downgrade drops both: the shipments stay, without their sale.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270196_sale_shipments"
down_revision: Union[str, None] = "20270195_document_message_copies"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "etiquetas_envio"
AUDIT = "etiquetas_envio_audit"
COLUMN = "sale_order_id"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('sale_shipments.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('sale_shipments.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.add_column(TABLE, sa.Column(COLUMN, sa.Integer(), nullable=True))
    op.create_foreign_key(f"{TABLE}_{COLUMN}_fkey", TABLE, "ventas_pedidos", [COLUMN], ["id"], ondelete="RESTRICT")
    op.create_index(f"ix_{TABLE}_{COLUMN}", TABLE, [COLUMN], postgresql_where=sa.text(f"{COLUMN} IS NOT NULL"))
    op.add_column(AUDIT, sa.Column(COLUMN, sa.Integer(), nullable=True))
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.drop_column(AUDIT, COLUMN)
    op.drop_column(TABLE, COLUMN)  # with its index and its foreign key
    _restore_lock_timeout()
