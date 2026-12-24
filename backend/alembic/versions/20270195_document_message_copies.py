"""document_message_copies: the copy in Odoo of the messages of a sale's chat

Revision ID: 20270195_document_message_copies
Revises: 20270194_ventas_fuera_invoices
Create Date: 2026-12-24

One new, empty table: the worker fills it. The downgrade drops it; the notes already in Odoo stay there, and an upgrade
after it finds them by their Message-Id instead of making them again. Only the ones somebody deleted in Odoo are made again.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270195_document_message_copies"
down_revision: Union[str, None] = "20270194_ventas_fuera_invoices"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "document_message_copies"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column(
            "message_id",
            sa.Integer(),
            sa.ForeignKey("document_messages.id", ondelete="CASCADE"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("odoo_move_id", sa.Integer(), nullable=False),
        sa.Column("odoo_note_id", sa.Integer(), nullable=True),
        sa.Column("copied_version", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_version", sa.DateTime(timezone=True), nullable=True),
        sa.Column("changed_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.String(300), nullable=True),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
