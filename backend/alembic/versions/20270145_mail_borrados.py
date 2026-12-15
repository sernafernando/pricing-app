"""Company mail: the log of deleted mail.

Revision ID: 20270145_mail_borrados
Revises: 20270144_preparacion_impresiones
Create Date: 2026-12-15

handoffs/mail-acciones-masivas-tarea.md S4 (owner: "si puede escribir puede borrar, pero queda un log con lo
borrado"): who deleted which mail, when, from which mailbox and folder, with its Message-ID, from, to, subject and
date, so it can be audited after the server's Trash is emptied. It outlives the user and the mailbox. A row is written
"pendiente" before the server acts and "confirmado" after, so a failure in between never loses the log.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270145_mail_borrados"
down_revision: Union[str, None] = "20270144_preparacion_impresiones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mail_borrados",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="SET NULL"), nullable=True),
        sa.Column("buzon_direccion", sa.String(255), nullable=False),
        sa.Column("carpeta", sa.String(255), nullable=False),
        sa.Column("uidvalidity", sa.BigInteger(), nullable=False),
        sa.Column("uid", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.String(255), nullable=True),
        sa.Column("de", sa.String(320), nullable=True),
        sa.Column("para", sa.JSON(), nullable=False),
        sa.Column("cc", sa.JSON(), nullable=False),
        sa.Column("asunto", sa.String(998), nullable=True),
        sa.Column("fecha", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destino", sa.String(270), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="confirmado"),
        sa.Column("borrado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_mail_borrados_usuario_id", "mail_borrados", ["usuario_id"])
    op.create_index("ix_mail_borrados_buzon_id", "mail_borrados", ["buzon_id"])
    op.create_index("ix_mail_borrados_borrado_at", "mail_borrados", ["borrado_at"])


def downgrade() -> None:
    op.drop_table("mail_borrados")
