"""AFIP corrector on use: `odoo_clientes.condicion_iva_verificada_el` + `cliente_condicion_iva_historial`.

Revision ID: 20270170_clientes_condicion_iva_corrector
Revises: 20270165_tn_orders_mirror_bigint
Create Date: 2026-12-22

When a customer is used, Pricing checks its IVA condition against ARCA at most once per 30 days (the new column
stamps the last ARCA answer) and corrects its own `odoo_clientes.condicion_fiscal`, one historial row per correction.
Both are new and empty: adding a nullable column and creating a table rewrite nothing.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270170_clientes_condicion_iva_corrector"
down_revision: Union[str, None] = "20270165_tn_orders_mirror_bigint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("odoo_clientes", sa.Column("condicion_iva_verificada_el", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "cliente_condicion_iva_historial",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "pricing_cust_id",
            sa.Integer(),
            sa.ForeignKey("odoo_clientes.pricing_cust_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("valor_anterior", sa.String(30), nullable=True),
        sa.Column("valor_nuevo", sa.String(30), nullable=False),
        sa.Column("condicion_arca", sa.String(64), nullable=False),
        sa.Column("fuente", sa.String(20), nullable=False),
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_cliente_condicion_iva_historial_pricing_cust_id",
        "cliente_condicion_iva_historial",
        ["pricing_cust_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_cliente_condicion_iva_historial_pricing_cust_id", table_name="cliente_condicion_iva_historial")
    op.drop_table("cliente_condicion_iva_historial")
    op.drop_column("odoo_clientes", "condicion_iva_verificada_el")
