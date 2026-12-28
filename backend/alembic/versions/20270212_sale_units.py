"""sale_units: the units ticked on a sale, with their serial

Revision ID: 20270212_sale_units
Revises: 20270208_load_serials_permission
Create Date: 2026-12-28

A sale is invoiced when all its units were scanned (`app/services/sale_units`), and a unit is in one live sale. Nothing
uses it until the serials are turned on (`serials.since`).

The serials of the trial products that were already sold were the last ones left in `product_serials` (20270208 moved the
others): now that a unit can say that it left, they move too, in no known sale, and that table goes away. The downgrade
builds it again and gives them back, as sold. It refuses while a unit is ticked on a sale: the version before could not
tell that it left, and would sell it again.
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270212_sale_units"
down_revision: Union[str, None] = "20270208_load_serials_permission"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "sale_units",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sale_id", sa.Integer(), sa.ForeignKey("ventas_pedidos.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("serial_unit_id", sa.Integer(), sa.ForeignKey("serial_units.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("by_hand", sa.Boolean(), nullable=False, server_default=sa.false()),
        _user("usuario_id"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        _user("removed_by_id"),
        sa.CheckConstraint("quantity > 0", name="ck_sale_units_quantity"),
        sa.CheckConstraint("serial_unit_id IS NULL OR (quantity = 1 AND NOT by_hand)", name="ck_sale_units_serial"),
        sa.CheckConstraint("sale_id IS NOT NULL OR serial_unit_id IS NOT NULL", name="ck_sale_units_sale"),
    )
    op.create_index(
        "uq_sale_units_serial_unit_id",
        "sale_units",
        ["serial_unit_id"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )
    op.create_index("ix_sale_units_sale_id", "sale_units", ["sale_id"])
    op.execute(
        """
        WITH moved AS (
            INSERT INTO serial_units (item_id, serial, created_at) SELECT item_id, serial, created_at FROM product_serials
            RETURNING id, item_id, created_at
        )
        INSERT INTO sale_units (item_id, serial_unit_id, created_at) SELECT item_id, id, created_at FROM moved
        """
    )
    op.drop_table("product_serials")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE sale_units IN ACCESS EXCLUSIVE MODE")
    ticked = "SELECT EXISTS (SELECT 1 FROM sale_units WHERE removed_at IS NULL AND sale_id IS NOT NULL)"
    if op.get_bind().execute(sa.text(ticked)).scalar():
        raise RuntimeError("There are units ticked on sales: going back would put them in stock again")
    op.create_table(
        "product_serials",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("serial", sa.String(100), nullable=False),
        sa.Column("sold", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("serial = trim(serial) AND serial <> ''", name="ck_product_serials_serial"),
    )
    op.create_index("uq_product_serials_serial", "product_serials", [sa.text("upper(serial)")], unique=True)
    op.create_index("ix_product_serials_item_id", "product_serials", ["item_id"])
    op.execute(
        "CREATE TEMP TABLE sold_ones ON COMMIT DROP AS SELECT serial_unit_id AS id FROM sale_units WHERE removed_at IS NULL"
    )
    op.drop_table("sale_units")
    # Nobody loaded the trial products' ones (`usuario_id`): 20270208's way back takes the ones that are left.
    op.execute(
        """
        WITH sold AS (
            DELETE FROM serial_units
            WHERE usuario_id IS NULL AND removed_at IS NULL AND id IN (SELECT id FROM sold_ones)
            RETURNING item_id, serial, created_at
        )
        INSERT INTO product_serials (item_id, serial, sold, created_at)
        SELECT item_id, serial, true, created_at FROM sold
        """
    )
