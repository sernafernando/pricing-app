"""Company mail E5: drafts kept in Pricing and the record of every mail sent.

Revision ID: 20270136_mail_envios
Revises: 20270135_mail_mensajes
Create Date: 2026-12-14

handoffs/mail-imap-plan.md §3: `mail_borradores` (from the inbox or a user's MCP) and `mail_envios` (who sent what,
from which mailbox, the result and whether the copy reached the server's Sent folder).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270136_mail_envios"
down_revision: Union[str, None] = "20270135_mail_mensajes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mail_borradores",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "en_respuesta_a", sa.BigInteger(), sa.ForeignKey("mail_mensajes.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("para", sa.JSON(), nullable=False),
        sa.Column("cc", sa.JSON(), nullable=False),
        sa.Column("asunto", sa.String(998), nullable=True),
        sa.Column("cuerpo", sa.Text(), nullable=True),
        sa.Column("origen", sa.String(8), nullable=False, server_default="ui"),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_mail_borradores_usuario_id", "mail_borradores", ["usuario_id"])
    op.create_table(
        "mail_envios",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "en_respuesta_a", sa.BigInteger(), sa.ForeignKey("mail_mensajes.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("message_id", sa.String(255), nullable=True),
        sa.Column("para", sa.JSON(), nullable=False),
        sa.Column("cc", sa.JSON(), nullable=False),
        sa.Column("asunto", sa.String(998), nullable=True),
        sa.Column("origen", sa.String(8), nullable=False, server_default="ui"),
        sa.Column("resultado", sa.String(16), nullable=False),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("copia_en_enviados", sa.String(8), nullable=True),
        sa.Column("enviado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_mail_envios_usuario_id", "mail_envios", ["usuario_id"])
    op.create_index("ix_mail_envios_buzon_id", "mail_envios", ["buzon_id"])


def downgrade() -> None:
    op.drop_table("mail_envios")
    op.drop_table("mail_borradores")
