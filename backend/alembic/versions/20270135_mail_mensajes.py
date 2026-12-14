"""Company mail E2: the messages read from each mailbox, their attachments' metadata and each folder's sync progress.

Revision ID: 20270135_mail_mensajes
Revises: 20270134_mail_buzones
Create Date: 2026-12-14

handoffs/mail-imap-plan.md §3.
- `mail_sync_estado`: per mailbox and folder, UIDVALIDITY, the newest UID read and the oldest (night backfill).
- `mail_mensajes`: one row per message of INBOX or the Sent folder, unique by (mailbox, folder, UIDVALIDITY, UID).
  The link columns (`cliente_cust_id`, `proveedor_id`, `vinculo_por`) are filled by the linking stage.
- `mail_adjuntos`: name, type and size only; the bytes stay on the server.
- `clientes_contactos.fuente` also takes 'mail': linking a mail by hand adds its address to the customer (owner 14/12).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270135_mail_mensajes"
down_revision: Union[str, None] = "20270134_mail_buzones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mail_sync_estado",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False),
        sa.Column("carpeta", sa.String(255), nullable=False),
        sa.Column("uidvalidity", sa.BigInteger(), nullable=True),
        sa.Column("ultimo_uid", sa.BigInteger(), nullable=True),
        sa.Column("backfill_hasta_uid", sa.BigInteger(), nullable=True),
        sa.Column("backfill_terminado", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("ultimo_sync", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_error", sa.String(500), nullable=True),
        sa.UniqueConstraint("buzon_id", "carpeta", name="uq_mail_sync_estado_carpeta"),
    )
    op.create_table(
        "mail_mensajes",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False),
        sa.Column("carpeta", sa.String(255), nullable=False),
        sa.Column("uidvalidity", sa.BigInteger(), nullable=False),
        sa.Column("uid", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.String(255), nullable=True),
        sa.Column("in_reply_to", sa.String(255), nullable=True),
        sa.Column("referencias", sa.Text(), nullable=True),
        sa.Column("hilo_id", sa.String(255), nullable=True),
        sa.Column("entrante", sa.Boolean(), nullable=False),
        sa.Column("de", sa.String(320), nullable=True),
        sa.Column("de_nombre", sa.String(255), nullable=True),
        sa.Column("para", sa.JSON(), nullable=False),
        sa.Column("cc", sa.JSON(), nullable=False),
        sa.Column("contraparte", sa.String(320), nullable=True),
        sa.Column("asunto", sa.String(998), nullable=True),
        sa.Column("fecha", sa.DateTime(timezone=True), nullable=True),
        sa.Column("texto", sa.Text(), nullable=True),
        sa.Column("html", sa.Text(), nullable=True),
        sa.Column("tiene_adjuntos", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("cliente_cust_id", sa.Integer(), nullable=True),
        sa.Column("proveedor_id", sa.Integer(), sa.ForeignKey("proveedores.id", ondelete="SET NULL"), nullable=True),
        sa.Column("vinculo_por", sa.String(16), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("buzon_id", "carpeta", "uidvalidity", "uid", name="uq_mail_mensajes_uid"),
    )
    op.create_index("ix_mail_mensajes_hilo_id", "mail_mensajes", ["hilo_id"])
    op.create_index("ix_mail_mensajes_de", "mail_mensajes", ["de"])
    op.create_index("ix_mail_mensajes_contraparte", "mail_mensajes", ["contraparte"])
    op.create_index("ix_mail_mensajes_cliente_cust_id", "mail_mensajes", ["cliente_cust_id"])
    op.create_index("ix_mail_mensajes_proveedor_id", "mail_mensajes", ["proveedor_id"])
    op.create_index("ix_mail_mensajes_buzon_fecha", "mail_mensajes", ["buzon_id", "fecha"])
    op.create_index("ix_mail_mensajes_buzon_message_id", "mail_mensajes", ["buzon_id", "carpeta", "message_id"])
    op.create_table(
        "mail_adjuntos",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "mensaje_id",
            sa.BigInteger(),
            sa.ForeignKey("mail_mensajes.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("indice", sa.Integer(), nullable=False),
        sa.Column("nombre", sa.String(255), nullable=True),
        sa.Column("tipo", sa.String(255), nullable=True),
        sa.Column("tamano", sa.Integer(), nullable=True),
    )
    op.drop_constraint("ck_clientes_contactos_fuente", "clientes_contactos", type_="check")
    op.create_check_constraint(
        "ck_clientes_contactos_fuente", "clientes_contactos", "fuente IN ('manual', 'whatsapp', 'mail')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM clientes_contactos WHERE fuente = 'mail'")
    op.drop_constraint("ck_clientes_contactos_fuente", "clientes_contactos", type_="check")
    op.create_check_constraint("ck_clientes_contactos_fuente", "clientes_contactos", "fuente IN ('manual', 'whatsapp')")
    op.drop_table("mail_adjuntos")
    op.drop_table("mail_mensajes")
    op.drop_table("mail_sync_estado")
