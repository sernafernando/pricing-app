"""CRM D4a item classes (D4 CRM PR 2b, handoffs/crm-d4-plan.md §9): the table `crm_clasificaciones`, the seller's
class (contacto efectivo, prospecto nuevo, cotización, seguimiento, incidente) of each Anura call and of each WhatsApp
conversation (one chat on one Buenos Aires day), or the mark `no_correspondia` on an unanswered chat that needed no
answer (owner L5), which keeps it out of response time. The day's classified counters are counted from it. A new table only;
no existing data changes and no permission is added (`crm.cargar_actividad` covers it).

Revision ID: 20270119_crm_clasificaciones
Revises: 20270111_crm_actividad_diaria (2a, merges first)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270119_crm_clasificaciones"
down_revision: Union[str, None] = "20270111_crm_actividad_diaria"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "crm_clasificaciones"
TIPOS = ("contacto_efectivo", "prospecto_nuevo", "cotizacion", "seguimiento", "incidente", "no_correspondia")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("origen", sa.String(10), nullable=False),
        sa.Column(
            "anura_llamada_id", sa.BigInteger(), sa.ForeignKey("anura_llamadas.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column(
            "whatsapp_chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("cust_id", sa.Integer(), nullable=True),
        sa.Column("clasificado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("clasificado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("anura_llamada_id", name="uq_crm_clasificaciones_llamada"),
        sa.UniqueConstraint("whatsapp_chat_id", "fecha", name="uq_crm_clasificaciones_chat_fecha"),
        sa.CheckConstraint(f"tipo IN ({', '.join(repr(t) for t in TIPOS)})", name="ck_crm_clasificaciones_tipo"),
        sa.CheckConstraint(
            "(origen = 'llamada' AND anura_llamada_id IS NOT NULL AND whatsapp_chat_id IS NULL) OR "
            "(origen = 'whatsapp' AND whatsapp_chat_id IS NOT NULL AND anura_llamada_id IS NULL)",
            name="ck_crm_clasificaciones_origen",
        ),
        sa.CheckConstraint(
            "tipo <> 'no_correspondia' OR origen = 'whatsapp'", name="ck_crm_clasificaciones_no_correspondia_whatsapp"
        ),
    )
    op.create_index("ix_crm_clasificaciones_usuario_fecha", TABLE, ["usuario_id", "fecha"])


def downgrade() -> None:
    op.drop_table(TABLE)
