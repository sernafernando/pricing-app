"""Mail: conversations of the grouped list, and each user's switch for it.

Revision ID: 20270183_mail_conversaciones
Revises: 20270185_control_deposito_viejos
Create Date: 2026-12-23

handoffs/mail-conversaciones-tarea.md. `mail_mensajes.conversacion` starts empty (the conversation is the thread the
mail already has); `mail_conversaciones_recalcular` fills it for the old mail that needs it. No row is changed here, and
the code before this migration keeps writing its rows without the column. No index: measured over ten times the mail of
production (test_mail_conversaciones_postgres), the ones tried saved nothing worth their writes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270183_mail_conversaciones"
down_revision: Union[str, None] = "20270185_control_deposito_viejos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("mail_mensajes", sa.Column("conversacion", sa.String(255), nullable=True))
    op.create_table(
        "mail_preferencias",
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("agrupar", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_table("mail_preferencias")
    op.drop_column("mail_mensajes", "conversacion")
