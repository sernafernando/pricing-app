"""WhatsApp sends: index whatsapp_envios.waha_id and mensaje_id

Revision ID: 20270109_whatsapp_envios_indices
Revises: 20270108_whatsapp_envios
Create Date: 2026-12-09

WAHA webhook (owner L5, handoffs/whatsapp-vendedores-tarea.md): each stored own message (webhook or poll) is matched to
its Pricing send by `waha_id`, and a message already linked by `mensaje_id` (`reconcile._vincular_envios`); the inbox's
author join reads the same two columns. Indexes only: no row changes.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20270109_whatsapp_envios_indices"
down_revision: Union[str, None] = "20270108_whatsapp_envios"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_whatsapp_envios_waha_id", "whatsapp_envios", ["waha_id"])
    op.create_index("ix_whatsapp_envios_mensaje_id", "whatsapp_envios", ["mensaje_id"])


def downgrade() -> None:
    op.drop_index("ix_whatsapp_envios_mensaje_id", table_name="whatsapp_envios")
    op.drop_index("ix_whatsapp_envios_waha_id", table_name="whatsapp_envios")
