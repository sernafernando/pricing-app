"""tb_sale_order_detail.sod_superseded_at: flag order lines GBP replaced when the order was re-saved

Revision ID: 20261203_sale_order_detail_superseded
Revises: 20261202_tienda_presets_compartidos
Create Date: 2026-12-02

When an order is edited and saved, GBP inserts a new set of lines (new `sod_id`) and moves the old set to its history.
The mirror upserts by `(comp_id, bra_id, soh_id, sod_id)` and kept both sets, so Preparación summed them
(handoffs/pedidos-doblados-tarea.md L1). The sync now flags the old lines with `sod_superseded_at` (NULL = live) and
every reader of `sod_qty` sums only live lines. No row is ever deleted (owner L3).

The edit-tracking columns the task names (`sod_isediting`, `sod_insertdate`, `sod_lastupdate`) already exist on the
table (legacy `backend/migrations/create_tb_sale_order_detail.sql`, model `SaleOrderDetail`); the sync only never
filled them. This revision adds only the flag column. No index: every reader already filters by
`(comp_id, bra_id, soh_id)` and the flag is a residual filter on a handful of rows per order.

LOCK NOTE: ADD COLUMN without a default is a catalog-only change, but it takes an ACCESS EXCLUSIVE lock on a table the
sync writes every few minutes, so upgrade and downgrade run with `lock_timeout = '5s'` and fail fast instead of
queueing every reader behind them. The transaction-local setting is restored afterwards because `env.py` runs every
pending revision in one transaction.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261203_sale_order_detail_superseded"
down_revision: Union[str, None] = "20261202_tienda_presets_compartidos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "tb_sale_order_detail"
COLUMN = "sod_superseded_at"
LOCK_TIMEOUT = "5s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('sod_superseded.lock_timeout_previo', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('sod_superseded.lock_timeout_previo'), true)")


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
