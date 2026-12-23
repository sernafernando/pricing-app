"""whatsapp_unread_starts / whatsapp_chat_reads: unread WhatsApp messages per Pricing user

Revision ID: 20270184_wa_unread
Revises: 20270179_wa_message_receipts
Create Date: 2026-12-23

Owner 23/12: each user has their own unread count per chat. Two new tables; no existing data changes. The tables
start empty: each user's count starts, at 0, the first time they open the inbox (so also for whoever gets WhatsApp
later). The index bounds the count of a chat to what the user has not seen; without it a chat already read is gone
through whole. Runs with `lock_timeout = '5s'` (as 20270179): it fails fast when it
cannot get a lock. Building the index blocks writes to `whatsapp_messages` meanwhile: 0.2 s for 295,000 messages, a
year of them (CT109).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270184_wa_unread"
down_revision: Union[str, None] = "20270179_wa_message_receipts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX = "ix_whatsapp_messages_chat_id_id"


def _user_id() -> sa.Column:
    return sa.Column("user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('wa_unread.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('wa_unread.lock_timeout_previous'), true)")


def upgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.create_table(
        "whatsapp_unread_starts",
        _user_id(),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("start_message_id", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "whatsapp_chat_reads",
        _user_id(),
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("last_read_message_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("marked_unread", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_whatsapp_chat_reads_chat_id", "whatsapp_chat_reads", ["chat_id"])
    op.create_index(INDEX, "whatsapp_messages", ["chat_id", "id"])
    if postgres:
        _restore_lock_timeout()


def downgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.drop_index(INDEX, table_name="whatsapp_messages")
    op.drop_table("whatsapp_chat_reads")
    op.drop_table("whatsapp_unread_starts")
    if postgres:
        _restore_lock_timeout()
