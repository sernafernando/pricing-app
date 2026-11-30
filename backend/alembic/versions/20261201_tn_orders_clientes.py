"""tn_orders customer link + cliente_datos_tn (Tienda Nube customer <-> our customer)

Revision ID: 20261201_tn_orders_clientes
Revises: 20261201_ml_metricas_presets_compartidos
Create Date: 2026-12-01

tn-ventas-directo L60b (design §8). Additive only: four nullable columns on `tn_orders` (our customer, how it was
matched, confidence, when) and a new table for TN values of fields our customer record has empty. `tb_customer` is
not touched. The `tienda_nube.orders` worker links the existing orders on its first run after deploy.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261201_tn_orders_clientes"
down_revision: Union[str, None] = "20261201_ml_metricas_presets_compartidos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tn_orders", sa.Column("cliente_id", sa.Integer(), nullable=True))
    op.add_column("tn_orders", sa.Column("cliente_match_source", sa.String(16), nullable=True))
    op.add_column("tn_orders", sa.Column("cliente_match_confidence", sa.Numeric(3, 2), nullable=True))
    op.add_column("tn_orders", sa.Column("cliente_matched_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_tn_orders_cliente_id", "tn_orders", ["cliente_id"])

    op.create_table(
        "cliente_datos_tn",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("cust_id", sa.Integer(), nullable=False),
        sa.Column("campo", sa.String(16), nullable=False),
        sa.Column("valor", sa.Text(), nullable=False),
        sa.Column("tn_order_id", sa.BigInteger(), nullable=False),
        sa.Column("observado_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("cust_id", "campo", "valor", name="uq_cliente_datos_tn_cust_campo_valor"),
    )
    op.create_index("ix_cliente_datos_tn_cust_id", "cliente_datos_tn", ["cust_id"])


def downgrade() -> None:
    op.drop_table("cliente_datos_tn")
    op.drop_index("ix_tn_orders_cliente_id", table_name="tn_orders")
    for column in ("cliente_matched_at", "cliente_match_confidence", "cliente_match_source", "cliente_id"):
        op.drop_column("tn_orders", column)
