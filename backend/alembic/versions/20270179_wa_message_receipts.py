"""whatsapp_messages.delivered_at / read_at: when the customer's phone received and read each message of ours

Revision ID: 20270179_wa_message_receipts
Revises: 20270177_ml_coupon_seed_used
Create Date: 2026-12-23

Owner 23/12: "podemos traer si el cliente leyó el mensaje?". WAHA's `message.ack` event sets them, once each. Nullable,
no default: messages stored before read NULL (= the time is not known; the tick alone is shown, never a made-up time).

LOCK NOTE: ADD COLUMN without a default is catalog-only (no rewrite) but takes an ACCESS EXCLUSIVE lock on
`whatsapp_messages`; upgrade and downgrade run with `lock_timeout = '5s'` and fail fast (55P03) instead of queueing
behind an open writer and blocking every reader. The setting is restored afterwards (`env.py` runs every pending
revision in one transaction).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270179_wa_message_receipts"
down_revision: Union[str, None] = "20270177_ml_coupon_seed_used"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "whatsapp_messages"
COLUMNS = ("delivered_at", "read_at")
LOCK_TIMEOUT = "5s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('wa_receipts.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('wa_receipts.lock_timeout_previous'), true)")


def upgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    for column in COLUMNS:
        op.add_column(TABLE, sa.Column(column, sa.DateTime(timezone=True), nullable=True))
    if postgres:
        _restore_lock_timeout()


def downgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    for column in reversed(COLUMNS):
        op.drop_column(TABLE, column)
    if postgres:
        _restore_lock_timeout()
