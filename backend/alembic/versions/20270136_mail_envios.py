"""Company mail E5: drafts kept in Pricing and the record of every mail sent.

Revision ID: 20270136_mail_envios
Revises: 20270135_mail_mensajes
Create Date: 2026-12-14

handoffs/mail-imap-plan.md §3: `mail_borradores` (from the inbox or a user's MCP) and `mail_envios` (who sent what,
from which mailbox, the result and whether the copy reached the server's Sent folder).

Also `crm_clasificaciones` takes mail items (owner 14/12: a customer's mail in Mi día can be closed "Listo", shared
like a chat's close): origen 'mail' with `mail_mensaje_id`, one row per mail item and day, and only the close
`no_correspondia`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270136_mail_envios"
down_revision: Union[str, None] = "20270135_mail_mensajes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORIGEN_ANTES = (
    "(origen = 'llamada' AND anura_llamada_id IS NOT NULL AND whatsapp_chat_id IS NULL) OR "
    "(origen = 'whatsapp' AND whatsapp_chat_id IS NOT NULL AND anura_llamada_id IS NULL)"
)
ORIGEN_AHORA = (
    "(origen = 'llamada' AND anura_llamada_id IS NOT NULL AND whatsapp_chat_id IS NULL AND mail_mensaje_id IS NULL) OR "
    "(origen = 'whatsapp' AND whatsapp_chat_id IS NOT NULL AND anura_llamada_id IS NULL AND mail_mensaje_id IS NULL) OR "
    "(origen = 'mail' AND mail_mensaje_id IS NOT NULL AND anura_llamada_id IS NULL AND whatsapp_chat_id IS NULL)"
)
CIERRE_ANTES = "tipo NOT IN ('no_correspondia', 'contactado_mail') OR origen = 'whatsapp'"
CIERRE_AHORA = "tipo NOT IN ('no_correspondia', 'contactado_mail') OR origen IN ('whatsapp', 'mail')"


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

    op.add_column(
        "crm_clasificaciones",
        sa.Column(
            "mail_mensaje_id", sa.BigInteger(), sa.ForeignKey("mail_mensajes.id", ondelete="CASCADE"), nullable=True
        ),
    )
    op.create_unique_constraint(
        "uq_crm_clasificaciones_mail_fecha", "crm_clasificaciones", ["mail_mensaje_id", "fecha"]
    )
    op.drop_constraint("ck_crm_clasificaciones_origen", "crm_clasificaciones", type_="check")
    op.create_check_constraint("ck_crm_clasificaciones_origen", "crm_clasificaciones", ORIGEN_AHORA)
    op.drop_constraint("ck_crm_clasificaciones_cierre_whatsapp", "crm_clasificaciones", type_="check")
    op.create_check_constraint("ck_crm_clasificaciones_cierre_whatsapp", "crm_clasificaciones", CIERRE_AHORA)
    op.create_check_constraint(
        "ck_crm_clasificaciones_mail_listo", "crm_clasificaciones", "origen <> 'mail' OR tipo = 'no_correspondia'"
    )


def downgrade() -> None:
    op.execute("DELETE FROM crm_clasificaciones WHERE origen = 'mail'")
    op.drop_constraint("ck_crm_clasificaciones_mail_listo", "crm_clasificaciones", type_="check")
    op.drop_constraint("ck_crm_clasificaciones_cierre_whatsapp", "crm_clasificaciones", type_="check")
    op.create_check_constraint("ck_crm_clasificaciones_cierre_whatsapp", "crm_clasificaciones", CIERRE_ANTES)
    op.drop_constraint("ck_crm_clasificaciones_origen", "crm_clasificaciones", type_="check")
    op.create_check_constraint("ck_crm_clasificaciones_origen", "crm_clasificaciones", ORIGEN_ANTES)
    op.drop_constraint("uq_crm_clasificaciones_mail_fecha", "crm_clasificaciones", type_="unique")
    op.drop_column("crm_clasificaciones", "mail_mensaje_id")
    op.drop_table("mail_envios")
    op.drop_table("mail_borradores")
