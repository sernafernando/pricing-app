"""ml_shipments_ops.notified_at: when ML last notified a change of the shipment (its `shipments` webhook)

Revision ID: 20270159_ml_shipments_notified_at
Revises: 20270158_clientes_vendedor_pricing
Create Date: 2026-12-18

Printing an ML label trusts our stored copy of the shipment only when it was read from ML after ML's last notification
about it (`last_synced_at >= notified_at`); otherwise it asks ML live first. The activity drain sets this column from
each `shipments` event before re-reading the shipment. Nullable, no default: existing rows read NULL (= no pending
notification known), which keeps today's behavior for them.

LOCK NOTE: ADD COLUMN without a default is catalog-only (no rewrite) but takes an ACCESS EXCLUSIVE lock on
`ml_shipments_ops`; upgrade and downgrade run with `lock_timeout = '5s'` and fail fast (55P03) instead of queueing
behind an open writer and blocking every reader. The setting is restored afterwards (`env.py` runs every pending
revision in one transaction).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270159_ml_shipments_notified_at"
down_revision: Union[str, None] = "20270158_clientes_vendedor_pricing"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ml_shipments_ops"
COLUMN = "notified_at"
LOCK_TIMEOUT = "5s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('ml_notified_at.lock_timeout_previo', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('ml_notified_at.lock_timeout_previo'), true)")


def upgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.add_column(TABLE, sa.Column(COLUMN, sa.DateTime(timezone=True), nullable=True))
    if postgres:
        _restore_lock_timeout()


def downgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.drop_column(TABLE, COLUMN)
    if postgres:
        _restore_lock_timeout()
