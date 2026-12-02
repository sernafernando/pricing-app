"""tb_sale_order_header.soh_borrado_en_gbp_at: flag orders GBP stopped returning instead of deleting them

Revision ID: 20261209_sale_order_header_borrado_en_gbp
Revises: 20261203_sale_order_detail_superseded
Create Date: 2026-12-02

`app/scripts/sync_archived_orders.py` (daily 06:15) deleted the header and every line of a local order created in the
last 180 days that GBP's `scriptSaleOrderHeader` answer did not hold. The owner ruled out deleting on absence
(handoffs/pedidos-doblados-tarea.md L3, L5 b): GBP purges old data for space, so the mirror must keep its copy. The
job now sets `soh_borrado_en_gbp_at` (NULL = GBP still returns the order) and clears it when the order comes back.
The lines stay untouched: readers hide them through their header. No index: readers filter by order key first and
the flag is a residual filter.

Chained after `20261203_sale_order_detail_superseded` (#2439), which adds the line-level flag on the same head.

LOCK NOTE: ADD COLUMN without a default is catalog-only but takes an ACCESS EXCLUSIVE lock on a table the sync writes
every few minutes, so upgrade and downgrade run with `lock_timeout = '5s'` (restored afterwards: `env.py` runs every
pending revision in one transaction).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261209_sale_order_header_borrado_en_gbp"
down_revision: Union[str, None] = "20261203_sale_order_detail_superseded"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "tb_sale_order_header"
COLUMN = "soh_borrado_en_gbp_at"
LOCK_TIMEOUT = "5s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('soh_borrado.lock_timeout_previo', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('soh_borrado.lock_timeout_previo'), true)")


def upgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.add_column(TABLE, sa.Column(COLUMN, sa.DateTime(), nullable=True))
    if postgres:
        _restore_lock_timeout()


def downgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.drop_column(TABLE, COLUMN)
    if postgres:
        _restore_lock_timeout()
