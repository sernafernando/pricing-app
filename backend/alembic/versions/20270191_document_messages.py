"""document_messages: the internal chat and the history of a document, first of a venta por fuera

Revision ID: 20270191_document_messages
Revises: 20270190_ventas_fuera_enter_orders
Create Date: 2026-12-23

Two new tables. The ventas por fuera that already exist get the first line of their history, who entered them and when.
The downgrade drops both tables with what they hold; the attached files stay on disk.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "20270191_document_messages"
down_revision: Union[str, None] = "20270190_ventas_fuera_enter_orders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MESSAGES = "document_messages"
ATTACHMENTS = "document_message_attachments"


def upgrade() -> None:
    op.create_table(
        MESSAGES,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_kind", sa.String(30), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("changes", JSONB(), nullable=True),
        sa.Column("mentions", JSONB(), nullable=True),
        sa.Column("author_user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('message', 'event')", name="ck_document_messages_kind"),
        sa.CheckConstraint(
            "kind = 'message' OR (edited_at IS NULL AND deleted_at IS NULL)", name="ck_document_messages_history"
        ),
    )
    op.create_index("ix_document_messages_document", MESSAGES, ["document_kind", "document_id", "id"])
    op.create_index("ix_document_messages_author", MESSAGES, ["author_user_id"])
    op.create_table(
        ATTACHMENTS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey(f"{MESSAGES}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("path", sa.String(300), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
    )
    op.create_index("ix_document_message_attachments_message", ATTACHMENTS, ["message_id"])
    op.execute(
        f"""
        INSERT INTO {MESSAGES} (document_kind, document_id, kind, body, author_user_id, created_at)
        SELECT 'sales_order', id, 'event', 'Creó la venta', creado_por_usuario_id, creado_el
        FROM ventas_pedidos WHERE canal = 'fuera' ORDER BY id
        """
    )


def downgrade() -> None:
    op.drop_table(ATTACHMENTS)
    op.drop_table(MESSAGES)
