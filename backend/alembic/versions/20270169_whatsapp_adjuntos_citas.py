"""WhatsApp inbox: attachments, forwards and quotes like WhatsApp

Revision ID: 20270169_whatsapp_adjuntos_citas
Revises: 20270170_clientes_condicion_iva_corrector
Create Date: 2026-12-22

Owner 22/12: "no se puede reenviar msj", "no se pueden adjuntar ni archivos ni documentos", and quotes "tiene que
funcionar como whatsapp".

- `whatsapp_envios`: `media_sha256`, `media_mimetype`, `media_nombre` (the file a send carries: a replay of the same
  `client_id` must carry the same file) and `reenvio_de_mensaje_id` (the message a forward re-sends). All nullable:
  a text send leaves them empty, as every existing row.
- `whatsapp_messages.reply_to_body`: the quoted text WhatsApp sends along with a reply (`replyTo.body`), shown when the
  quoted message itself is not stored.
No data changes; downgrade drops exactly these columns and the index on `reenvio_de_mensaje_id`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270169_whatsapp_adjuntos_citas"
down_revision: Union[str, None] = "20270170_clientes_condicion_iva_corrector"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("whatsapp_envios", sa.Column("media_sha256", sa.String(64), nullable=True))
    op.add_column("whatsapp_envios", sa.Column("media_mimetype", sa.String(100), nullable=True))
    op.add_column("whatsapp_envios", sa.Column("media_nombre", sa.String(255), nullable=True))
    op.add_column(
        "whatsapp_envios",
        sa.Column(
            "reenvio_de_mensaje_id",
            sa.BigInteger(),
            sa.ForeignKey("whatsapp_messages.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # The FK's ON DELETE SET NULL looks rows up by it.
    op.create_index("ix_whatsapp_envios_reenvio_de_mensaje_id", "whatsapp_envios", ["reenvio_de_mensaje_id"])
    op.add_column("whatsapp_messages", sa.Column("reply_to_body", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_index("ix_whatsapp_envios_reenvio_de_mensaje_id", table_name="whatsapp_envios")
    op.drop_column("whatsapp_messages", "reply_to_body")
    op.drop_column("whatsapp_envios", "reenvio_de_mensaje_id")
    op.drop_column("whatsapp_envios", "media_nombre")
    op.drop_column("whatsapp_envios", "media_mimetype")
    op.drop_column("whatsapp_envios", "media_sha256")
