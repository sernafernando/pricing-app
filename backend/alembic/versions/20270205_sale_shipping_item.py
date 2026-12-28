"""The shipping item of a sale: the prices by zone and size, and what each sale charges for its shipment

Revision ID: 20270205_sale_shipping_item
Revises: 20270209_mp_pending_releases
Create Date: 2026-12-28

Two new, empty tables and three empty columns: nothing stored changes.
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270205_sale_shipping_item"
down_revision: Union[str, None] = "20270209_mp_pending_releases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LINES = ("ventas_pedido_lineas", "ventas_documento_lineas")


def upgrade() -> None:
    op.create_table(
        "shipping_prices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("zone", sa.String(20), nullable=False),
        sa.Column("size", sa.String(10), nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("zone IN ('CABA', 'Cordón 1', 'Cordón 2', 'Cordón 3')", name="ck_shipping_prices_zone"),
        sa.CheckConstraint("size IN ('chico', 'mediano', 'grande')", name="ck_shipping_prices_size"),
        sa.CheckConstraint("price > 0", name="ck_shipping_prices_price"),
    )
    op.create_index("ix_shipping_prices_zone_size", "shipping_prices", ["zone", "size", "valid_from"])
    op.create_index("ix_shipping_prices_user_id", "shipping_prices", ["user_id"])
    op.create_table(
        "sale_shipping_charges",
        sa.Column(
            "shipment_id", sa.Integer(), sa.ForeignKey("etiquetas_envio.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("zone", sa.String(20), nullable=True),
        sa.Column("size", sa.String(10), nullable=True),
        sa.Column("size_by_hand", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("price", sa.Numeric(12, 2), nullable=True),
        sa.Column("price_by_hand", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("waived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("waived_by_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("price > 0", name="ck_sale_shipping_charges_price"),
        sa.CheckConstraint("price IS NOT NULL OR waived_at IS NOT NULL", name="ck_sale_shipping_charges_known"),
    )
    op.create_index("ix_sale_shipping_charges_waived_by_id", "sale_shipping_charges", ["waived_by_id"])
    for table in LINES:
        op.add_column(table, sa.Column("waived_price", sa.Numeric(22, 10), nullable=True))
    op.add_column(
        "ventas_pedido_lineas",
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("etiquetas_envio.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_ventas_pedido_lineas_shipment_id", "ventas_pedido_lineas", ["shipment_id"])


def downgrade() -> None:
    op.drop_index("ix_ventas_pedido_lineas_shipment_id", table_name="ventas_pedido_lineas")
    op.drop_column("ventas_pedido_lineas", "shipment_id")
    for table in LINES:
        op.drop_column(table, "waived_price")
    op.drop_table("sale_shipping_charges")
    op.drop_table("shipping_prices")
