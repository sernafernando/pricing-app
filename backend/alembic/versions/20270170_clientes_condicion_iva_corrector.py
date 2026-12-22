"""AFIP corrector on use: `cliente_condicion_iva` + `cliente_condicion_iva_historial`.

Revision ID: 20270170_clientes_condicion_iva_corrector
Revises: 20270171_mcp_primera_clasica_aprobacion
Create Date: 2026-12-22

When a customer is used, Pricing checks its IVA condition against ARCA at most once per 30 days and keeps the
corrected condition in `cliente_condicion_iva` (the GBP mirror `tb_customer` is overwritten by every sync, so it
cannot hold it), one historial row per correction. Two new, empty tables: nothing existing is rewritten or locked.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270170_clientes_condicion_iva_corrector"
down_revision: Union[str, None] = "20270171_mcp_primera_clasica_aprobacion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cliente_condicion_iva",
        sa.Column("cust_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("condicion_fiscal", sa.String(255), nullable=True),
        sa.Column("fc_id", sa.Integer(), nullable=True),
        sa.Column("condicion_origen", sa.String(255), nullable=True),
        sa.Column("verificada_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actualizado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "cliente_condicion_iva_historial",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("cust_id", sa.Integer(), nullable=False),
        sa.Column("valor_anterior", sa.String(255), nullable=True),
        sa.Column("valor_nuevo", sa.String(255), nullable=False),
        sa.Column("condicion_arca", sa.String(64), nullable=False),
        sa.Column("fuente", sa.String(20), nullable=False),
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_cliente_condicion_iva_historial_cust_id", "cliente_condicion_iva_historial", ["cust_id"])


def downgrade() -> None:
    op.drop_index("ix_cliente_condicion_iva_historial_cust_id", table_name="cliente_condicion_iva_historial")
    op.drop_table("cliente_condicion_iva_historial")
    op.drop_table("cliente_condicion_iva")
