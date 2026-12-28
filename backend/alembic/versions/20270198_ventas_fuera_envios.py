"""ventas_fuera_envios: the manual shipment of a venta por fuera and its real cost

Revision ID: 20270198_ventas_fuera_envios
Revises: 20270197_sale_shipments
Create Date: 2026-12-28

One new, empty table. The worker ties the recent invoices; `app/scripts/vincular_envios_ventas_fuera.py` fills the past.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270198_ventas_fuera_envios"
down_revision: Union[str, None] = "20270197_sale_shipments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ventas_fuera_envios"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ct_transaction", sa.BigInteger(), nullable=False),
        sa.Column("etiqueta_id", sa.Integer(), sa.ForeignKey("etiquetas_envio.id", ondelete="CASCADE"), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.Column("costo", sa.Numeric(18, 2), nullable=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decidido_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("ct_transaction", "etiqueta_id", name="uq_ventas_fuera_envios_ct_etiqueta"),
        sa.CheckConstraint(
            "estado IN ('seguro', 'probable', 'confirmado', 'rechazado')", name="ck_ventas_fuera_envios_estado"
        ),
    )
    op.create_index("ix_ventas_fuera_envios_etiqueta_id", TABLE, ["etiqueta_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
