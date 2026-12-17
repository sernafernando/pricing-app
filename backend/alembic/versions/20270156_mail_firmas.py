"""Mail signatures: one per user or per mailbox, and the one a draft goes out with.

Revision ID: 20270156_mail_firmas
Revises: 20270155_tn_push_pendiente
Create Date: 2026-12-17

handoffs/mail-firmas-tarea.md: each user edits their own signature, an admin (`mail.administrar`) everyone's and the
general mailboxes'. A row belongs to exactly one user or one mailbox. New table and a new nullable column: no data is
changed.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270156_mail_firmas"
down_revision: Union[str, None] = "20270155_tn_push_pendiente"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mail_firmas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True),
        sa.Column("buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=True),
        sa.Column("logo_url", sa.String(500), nullable=True),
        sa.Column("contenido", sa.Text(), nullable=False),
        sa.Column("cargo", sa.String(100), nullable=True),
        sa.Column("telefono", sa.String(50), nullable=True),
        sa.Column("actualizado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("(usuario_id IS NULL) <> (buzon_id IS NULL)", name="ck_mail_firmas_duenio"),
        sa.UniqueConstraint("usuario_id", name="uq_mail_firmas_usuario_id"),
        sa.UniqueConstraint("buzon_id", name="uq_mail_firmas_buzon_id"),
    )
    op.add_column("mail_borradores", sa.Column("firma", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_borradores", "firma")
    op.drop_table("mail_firmas")
