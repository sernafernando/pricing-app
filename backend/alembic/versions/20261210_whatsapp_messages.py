"""whatsapp_phones, whatsapp_chats, whatsapp_messages (WAHA stage 1 PR1) + the Ventas_General phone

Revision ID: 20261210_whatsapp_messages
Revises: 20261220_commercial_transactions_borrado_en_gbp (merge order: #2445 -> #2447 -> #2448)
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "20261210_whatsapp_messages"
down_revision: Union[str, None] = "20261220_commercial_transactions_borrado_en_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_phones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session", sa.String(100), nullable=False, unique=True),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("sm_id", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("reconciled_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pass_offset", sa.Integer(), nullable=True),
        sa.Column("pass_newest", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("webhook_last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(30), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "whatsapp_chats",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("phone_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id"), nullable=False),
        sa.Column("chat_key", sa.String(100), nullable=False),
        sa.Column("jid", sa.String(100), nullable=False),
        sa.Column("peer_phone", sa.String(20), nullable=True),
        sa.Column("contact_name", sa.String(255), nullable=True),
        sa.Column("is_group", sa.Boolean(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outbound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("phone_id", "chat_key", name="uq_whatsapp_chats_phone_key"),
    )
    op.create_index("ix_whatsapp_chats_peer_phone", "whatsapp_chats", ["peer_phone"])
    op.create_table(
        "whatsapp_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("waha_id", sa.String(255), nullable=False, unique=True),
        sa.Column("phone_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id"), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id"), nullable=False),
        sa.Column("from_me", sa.Boolean(), nullable=False),
        sa.Column("sender_jid", sa.String(100), nullable=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(50), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("reply_to_waha_id", sa.String(255), nullable=True),
        sa.Column("ack", sa.SmallInteger(), nullable=True),
        sa.Column("has_media", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("media_mimetype", sa.String(100), nullable=True),
        sa.Column("media_size", sa.BigInteger(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("edit_history", JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_whatsapp_messages_chat_ts", "whatsapp_messages", ["chat_id", "ts"])
    op.create_index("ix_whatsapp_messages_phone_ts", "whatsapp_messages", ["phone_id", "ts"])
    # The shared sales phone (owner L7): no vendedor of its own, chats belong to their customer's vendedor.
    op.execute("INSERT INTO whatsapp_phones (session, label) VALUES ('Ventas_General', 'General')")


def downgrade() -> None:
    op.drop_table("whatsapp_messages")
    op.drop_table("whatsapp_chats")
    op.drop_table("whatsapp_phones")
