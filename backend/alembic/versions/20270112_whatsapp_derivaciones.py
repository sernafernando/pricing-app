"""WhatsApp hand-off to the seller's own WhatsApp: whatsapp_derivaciones and rrhh_empleados.whatsapp

Revision ID: 20270112_whatsapp_derivaciones
Revises: 20270116_whatsapp_familiares_duenio
Create Date: 2026-12-09

W4 (handoffs/whatsapp-vendedores-plan.md §2-§3). Owner L1: "si aprieta un botón le avise al cliente y le hable con
su whatsapp". The seller's number hangs off his legajo (owner: "con su legajo y ahí tenemos la únificación").

- `rrhh_empleados.whatsapp`: the seller's personal WhatsApp, digits with the country code (549...). Edited in the
  legajo screen (not here).
- `whatsapp_derivaciones`: one row per hand-off text sent (`envio_id` unique), the latest per chat makes the chat
  that seller's in "Míos".
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270112_whatsapp_derivaciones"
down_revision: Union[str, None] = "20270116_whatsapp_familiares_duenio"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("rrhh_empleados", sa.Column("whatsapp", sa.String(20), nullable=True))
    op.create_table(
        "whatsapp_derivaciones",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id"), nullable=False),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("empleado_id", sa.Integer(), sa.ForeignKey("rrhh_empleados.id", ondelete="SET NULL"), nullable=True),
        sa.Column("numero_destino", sa.String(20), nullable=False),
        sa.Column("phone_destino_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id"), nullable=True),
        sa.Column("envio_id", sa.BigInteger(), sa.ForeignKey("whatsapp_envios.id"), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_whatsapp_derivaciones_chat_id", "whatsapp_derivaciones", ["chat_id"])


def downgrade() -> None:
    op.drop_index("ix_whatsapp_derivaciones_chat_id", table_name="whatsapp_derivaciones")
    op.drop_table("whatsapp_derivaciones")
    op.drop_column("rrhh_empleados", "whatsapp")
