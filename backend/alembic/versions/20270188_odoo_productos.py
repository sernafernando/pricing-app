"""odoo-roadmap track C (P3): `odoo_productos`, the map between a Pricing product and its Odoo product.

New empty table only: nothing is loaded here and nothing is sent to Odoo. The downgrade drops it (the Odoo products keep
their `pricing_item_id`, so a later run links them again). See `app/models/odoo_producto.py`.

Revision ID: 20270188_odoo_productos
Revises: 20270186_customer_email_index
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270188_odoo_productos"
down_revision: Union[str, None] = "20270186_customer_email_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "odoo_productos"
IX_ESTADO = "ix_odoo_productos_estado"


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("pricing_item_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("gbp_item_id", sa.Integer(), nullable=True),
        sa.Column("odoo_product_id", sa.Integer(), nullable=True),
        sa.Column("odoo_template_id", sa.Integer(), nullable=True),
        sa.Column("estado", sa.String(12), nullable=False, server_default="pendiente"),
        sa.Column("hash_enviado", sa.String(64), nullable=True),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ultimo_error", sa.String(300), nullable=True),
        sa.Column("ultimo_intento_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sincronizado_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("gbp_item_id", name="odoo_productos_gbp_item_id_key"),
        sa.UniqueConstraint("odoo_product_id", name="odoo_productos_odoo_product_id_key"),
        sa.UniqueConstraint("odoo_template_id", name="odoo_productos_odoo_template_id_key"),
        sa.CheckConstraint("pricing_item_id > 0", name="ck_odoo_productos_pricing_item_id_positivo"),
        sa.CheckConstraint("gbp_item_id IS NULL OR gbp_item_id > 0", name="ck_odoo_productos_gbp_item_id_positivo"),
        sa.CheckConstraint(
            "(odoo_product_id IS NULL AND odoo_template_id IS NULL) "
            "OR (odoo_product_id IS NOT NULL AND odoo_template_id IS NOT NULL "
            "AND odoo_product_id > 0 AND odoo_template_id > 0)",
            name="ck_odoo_productos_ids_odoo",
        ),
        sa.CheckConstraint("estado IN ('pendiente', 'sincronizado', 'observado')", name="ck_odoo_productos_estado"),
        sa.CheckConstraint(
            "estado <> 'sincronizado' OR (odoo_product_id IS NOT NULL AND hash_enviado IS NOT NULL)",
            name="ck_odoo_productos_sincronizado",
        ),
    )
    op.create_index(IX_ESTADO, TABLA, ["estado"])


def downgrade() -> None:
    op.drop_index(IX_ESTADO, table_name=TABLA)
    op.drop_table(TABLA)
