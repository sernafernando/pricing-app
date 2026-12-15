"""Company mail: read and unread mail.

Revision ID: 20270143_mail_leido
Revises: 20270142_clientes_crear_permiso
Create Date: 2026-12-15

Owner 15/12: he could not tell read mail from unread, and wants it both ways. `mail_mensajes.leido` follows the
server's \\Seen (read by `mail.sync`); a mail opened in Pricing is read at once and `leido_pendiente` until the next pass
flags it \\Seen on the server. Sent mail is read. The received mail stored so far starts unread: the next pass reads its
\\Seen from the server.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270143_mail_leido"
down_revision: Union[str, None] = "20270142_clientes_crear_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("mail_mensajes", sa.Column("leido", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column(
        "mail_mensajes", sa.Column("leido_pendiente", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.execute("UPDATE mail_mensajes SET leido = true WHERE entrante = false")
    # `no_leidos` counts on every inbox reload: an index over the unread received mail only, which stays small.
    op.create_index(
        "ix_mail_mensajes_no_leidos",
        "mail_mensajes",
        ["buzon_id"],
        postgresql_where=sa.text("entrante AND NOT leido"),
    )


def downgrade() -> None:
    op.drop_index("ix_mail_mensajes_no_leidos", table_name="mail_mensajes")
    op.drop_column("mail_mensajes", "leido_pendiente")
    op.drop_column("mail_mensajes", "leido")
