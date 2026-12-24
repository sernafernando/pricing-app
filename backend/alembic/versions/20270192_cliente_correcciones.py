"""cliente_correcciones: contact data of a customer corrected in Pricing, field by field

Revision ID: 20270192_cliente_correcciones
Revises: 20270191_document_messages
Create Date: 2026-12-23

One new table, nothing existing is touched. One row per corrected field with our value and the one GBP had then: the
correction stands while GBP keeps it, and stays here as replaced when GBP changes it. At most one in force per customer
and field.

The table starts empty: the customers edited before it are compared with GBP by the weekly full.

The downgrade drops the table. The corrected values stay in `tb_customer`, but nothing protects them any more.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270192_cliente_correcciones"
down_revision: Union[str, None] = "20270191_document_messages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "cliente_correcciones"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cust_id", sa.Integer(), nullable=False),
        sa.Column("campo", sa.String(32), nullable=False),
        sa.Column("valor", sa.Text(), nullable=True),
        sa.Column("valor_gbp", sa.Text(), nullable=True),
        sa.Column("editado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("editado_el", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("reemplazada_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valor_gbp_nuevo", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "campo IN ('cust_name', 'cust_email', 'cust_phone1', 'cust_cellphone', 'cust_address', 'cust_city', "
            "'cust_zip')",
            name="ck_cliente_correcciones_campo",
        ),
    )
    op.create_index("ix_cliente_correcciones_editado_por", TABLE, ["editado_por"])
    op.create_index(
        "uq_cliente_correcciones_vigente",
        TABLE,
        ["cust_id", "campo"],
        unique=True,
        postgresql_where=sa.text("reemplazada_el IS NULL"),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
