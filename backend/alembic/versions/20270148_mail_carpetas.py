"""Company mail: every folder of each mailbox.

Revision ID: 20270148_mail_carpetas
Revises: 20270147_gbp_ws_vendedores
Create Date: 2026-12-16

handoffs/mail-todas-las-carpetas-tarea.md (owner: "Sí, todas las carpetas"): the sync reads every folder LIST answers,
not only INBOX and Sent. Each folder's state row keeps what LIST says of it (hierarchy delimiter, flags, still on the
server) for the folder tree; a mail moved without a known new UID is taken over by `huella` when it has no Message-ID,
and remembers where it was (`movido_desde`) until it has one.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270148_mail_carpetas"
down_revision: Union[str, None] = "20270147_gbp_ws_vendedores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("mail_sync_estado", sa.Column("delimitador", sa.String(8), nullable=True))
    op.add_column("mail_sync_estado", sa.Column("atributos", sa.JSON(), nullable=True))
    op.add_column(
        "mail_sync_estado", sa.Column("en_servidor", sa.Boolean(), nullable=False, server_default=sa.text("true"))
    )
    op.add_column("mail_mensajes", sa.Column("huella", sa.String(64), nullable=True))
    op.add_column("mail_mensajes", sa.Column("movido_desde", sa.JSON(), nullable=True))
    op.add_column("mail_mensajes", sa.Column("movido_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_mail_mensajes_buzon_huella", "mail_mensajes", ["buzon_id", "carpeta", "huella"])


def downgrade() -> None:
    op.drop_index("ix_mail_mensajes_buzon_huella", table_name="mail_mensajes")
    op.drop_column("mail_mensajes", "movido_at")
    op.drop_column("mail_mensajes", "movido_desde")
    op.drop_column("mail_mensajes", "huella")
    op.drop_column("mail_sync_estado", "en_servidor")
    op.drop_column("mail_sync_estado", "atributos")
    op.drop_column("mail_sync_estado", "delimitador")
