"""WhatsApp sends from the inbox: whatsapp_envios (idempotency by client_id)

Revision ID: 20270108_whatsapp_envios
Revises: 20270107_nubimetrics
Create Date: 2026-12-09

W1 (handoffs/whatsapp-vendedores-plan.md Design §1; B6 of waha-bandeja-plan.md). Owner 09/12: "Por default debería
responder con el número al cuál le llegó el mensaje".

- Table `whatsapp_envios`: one row per send, keyed by the browser's `client_id` (unique), so a retry never sends
  twice; `estado` pendiente / enviado / error / incierto (no answer: never resent by itself); `waha_id` and
  `mensaje_id` point at the stored sent message.
- No permission seed: `whatsapp.responder` was seeded by `20270102_whatsapp_responder_accesos`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270108_whatsapp_envios"
down_revision: Union[str, None] = "20270107_nubimetrics"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_envios",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("client_id", sa.String(64), nullable=False, unique=True),
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id"), nullable=False),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("estado", sa.String(10), nullable=False),
        sa.Column("waha_id", sa.String(255), nullable=True),
        sa.Column(
            "mensaje_id", sa.BigInteger(), sa.ForeignKey("whatsapp_messages.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("error", sa.String(200), nullable=True),
        sa.Column("reply_to_waha_id", sa.String(255), nullable=True),
        sa.Column(
            "cliente_ajeno_confirmado_por",
            sa.Integer(),
            sa.ForeignKey("usuarios.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("estado IN ('pendiente', 'enviado', 'error', 'incierto')", name="ck_whatsapp_envios_estado"),
    )
    op.create_index("ix_whatsapp_envios_chat_id", "whatsapp_envios", ["chat_id"])
    # Looked up by the sent message (enviado_por, the reconcile, the WAHA webhook).
    op.create_index("ix_whatsapp_envios_waha_id", "whatsapp_envios", ["waha_id"])
    op.create_index("ix_whatsapp_envios_mensaje_id", "whatsapp_envios", ["mensaje_id"])


def downgrade() -> None:
    op.drop_index("ix_whatsapp_envios_mensaje_id", table_name="whatsapp_envios")
    op.drop_index("ix_whatsapp_envios_waha_id", table_name="whatsapp_envios")
    op.drop_index("ix_whatsapp_envios_chat_id", table_name="whatsapp_envios")
    op.drop_table("whatsapp_envios")
