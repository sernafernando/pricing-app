"""whatsapp_unread_starts / whatsapp_chat_reads: unread WhatsApp messages per Pricing user

Revision ID: 20270184_wa_unread
Revises: 20270179_wa_message_receipts
Create Date: 2026-12-23

Owner 23/12: each user has their own unread count per chat. New tables; no existing data changes. It starts at 0
for everybody on the deploy day: today's users get their start here, later ones the first time they open the inbox.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270184_wa_unread"
down_revision: Union[str, None] = "20270179_wa_message_receipts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _user_id() -> sa.Column:
    return sa.Column("user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)


def upgrade() -> None:
    op.create_table(
        "whatsapp_unread_starts",
        _user_id(),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "whatsapp_chat_reads",
        _user_id(),
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("last_read_message_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("marked_unread", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute("INSERT INTO whatsapp_unread_starts (user_id) SELECT id FROM usuarios")
    op.create_index("ix_whatsapp_chat_reads_chat_id", "whatsapp_chat_reads", ["chat_id"])


def downgrade() -> None:
    op.drop_table("whatsapp_chat_reads")
    op.drop_table("whatsapp_unread_starts")
