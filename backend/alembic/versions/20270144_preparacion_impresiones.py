"""Etiquetas ML print log and per-shipment print claims (handoffs/etiquetas-preset-log-duplicada-tarea.md S2, S3).

- `preparacion_impresiones`: who printed, when, mode, reprint yes/no, shipping type, the exact tab filters and preset,
  the date chosen in the modal, the shipments asked and the ones ML printed (S3). Its user FK is ON DELETE RESTRICT:
  the audit log never disappears with a user (users are deactivated, not deleted).
- `preparacion_impresion_envios`: one row per shipment of a print, `pendiente` while ML is downloading and `impreso`
  once the label bytes came back. The partial unique index on `shipment_id WHERE reimpresion = false` is the S2 guard:
  a shipment can be printed by a non-reprint only once, even with two users or two clicks at the same time.

New tables only; the downgrade drops them.

Revision ID: 20270144_preparacion_impresiones
Revises: 20270143_mail_leido
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270144_preparacion_impresiones"
down_revision: Union[str, None] = "20270143_mail_leido"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

IMPRESIONES = "preparacion_impresiones"
ENVIOS = "preparacion_impresion_envios"
UNICO = "uq_preparacion_impresion_envios_shipment_no_reimpresion"


def upgrade() -> None:
    op.create_table(
        IMPRESIONES,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modo", sa.String(20), nullable=False),
        sa.Column("reimpresion", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("filtros", postgresql.JSONB(), nullable=False),
        sa.Column("fecha_envio", sa.Date(), nullable=True),
        sa.Column("shipment_ids", postgresql.JSONB(), nullable=False),
        sa.Column("impresos", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.CheckConstraint("modo IN ('lote', 'seleccion', 'individual')", name="ck_preparacion_impresiones_modo"),
        sa.CheckConstraint("tipo IN ('flex', 'turbo', 'colecta')", name="ck_preparacion_impresiones_tipo"),
    )
    op.create_index("ix_preparacion_impresiones_usuario_id", IMPRESIONES, ["usuario_id"])
    op.create_index("ix_preparacion_impresiones_created_at", IMPRESIONES, ["created_at"])

    op.create_table(
        ENVIOS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "impresion_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{IMPRESIONES}.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("shipment_id", sa.String(50), nullable=False),
        sa.Column("reimpresion", sa.Boolean(), nullable=False),
        sa.Column("estado", sa.String(20), server_default=sa.text("'pendiente'"), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("estado IN ('pendiente', 'impreso')", name="ck_preparacion_impresion_envios_estado"),
    )
    op.create_index("ix_preparacion_impresion_envios_impresion_id", ENVIOS, ["impresion_id"])
    op.create_index("ix_preparacion_impresion_envios_shipment_id", ENVIOS, ["shipment_id"])
    op.create_index(UNICO, ENVIOS, ["shipment_id"], unique=True, postgresql_where=sa.text("reimpresion = false"))


def downgrade() -> None:
    op.drop_index(UNICO, table_name=ENVIOS)
    op.drop_index("ix_preparacion_impresion_envios_shipment_id", table_name=ENVIOS)
    op.drop_index("ix_preparacion_impresion_envios_impresion_id", table_name=ENVIOS)
    op.drop_table(ENVIOS)
    op.drop_index("ix_preparacion_impresiones_created_at", table_name=IMPRESIONES)
    op.drop_index("ix_preparacion_impresiones_usuario_id", table_name=IMPRESIONES)
    op.drop_table(IMPRESIONES)
