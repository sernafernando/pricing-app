"""Trial products: eleven invented ones to try a sale, its serials and its invoice, and who may use them

Revision ID: 20270204_trial_products
Revises: 20270201_mp_transferencias
Create Date: 2026-12-28

odoo-roadmap J, part 3. Three new tables and the permission `ventas_fuera.use_trial_products`, for ADMIN only.
Nothing that exists changes, and nothing is written in GBP nor in Odoo.
- PRUEBA-SERIE has one unit that arrived and has no serial yet, so it is not stock, to try giving it its number, and one serial already sold.
- The EANs start with 2, the range of a shop's own codes: no maker uses them.
- Going back leaves the drafts that have a trial product, and its row in `odoo_productos`: nothing invoices them,
  because a product that does not exist cannot be invoiced. Annul those sales first.
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270204_trial_products"
down_revision: Union[str, None] = "20270201_mp_transferencias"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "ventas_fuera.use_trial_products"
BASE = 900_000_000

# number, code, name, EAN, VAT, cost, price, units (None: unlimited, or built from its parts), needs a serial
PRODUCTS = [
    (1, "PRUEBA-SERIE", "Monitor de prueba", "2900000000018", "21", 100000, 130000, 10, True),
    (2, "PRUEBA-SINSERIE", "Mouse de prueba", "2900000000025", "21", 10000, 13000, 50, False),
    (3, "PRUEBA-ILIMITADO", "Servicio de prueba", "2900000000032", "21", 5000, 6500, None, False),
    (4, "PRUEBA-GABINETE", "Gabinete de prueba", "2900000000049", "10.5", 40000, 52000, 20, False),
    (5, "PRUEBA-MOTHER", "Motherboard de prueba", "2900000000056", "10.5", 80000, 104000, 10, True),
    (6, "PRUEBA-MEMORIA", "Memoria 8 GB de prueba", "2900000000063", "10.5", 30000, 39000, 20, True),
    (7, "PRUEBA-DISCO-480", "Disco 480 GB de prueba", "2900000000070", "10.5", 40000, 52000, 10, True),
    (8, "PRUEBA-DISCO-960", "Disco 960 GB de prueba", "2900000000087", "10.5", 70000, 91000, 10, True),
    (9, "PRUEBA-PC-A", "PC de prueba A: 8 GB, disco 480 GB", "2900000000094", "10.5", 190000, 247000, None, False),
    (10, "PRUEBA-PC-B", "PC de prueba B: 16 GB, disco 480 GB", "2900000000100", "10.5", 220000, 286000, None, False),
    (
        11,
        "PRUEBA-PC-C-WP",
        "PC de prueba C: 16 GB, disco 960 GB, Windows Pro",
        "2900000000117",
        "10.5",
        250000,
        325000,
        None,
        False,
    ),
]

# PC, part, quantity
PARTS = [
    (9, 4, 1),
    (9, 5, 1),
    (9, 6, 1),
    (9, 7, 1),
    (10, 4, 1),
    (10, 5, 1),
    (10, 6, 2),
    (10, 7, 1),
    (11, 4, 1),
    (11, 5, 1),
    (11, 6, 2),
    (11, 8, 1),
]
WITHOUT_SERIAL_YET = {1: 1}
ALREADY_SOLD = {1: 1}


def _serials() -> list[dict]:
    """One per unit, numbered by product; those already sold come after the free ones and are not here any more."""
    rows = []
    for number, code, *_, units, needs_serial in PRODUCTS:
        if not needs_serial:
            continue
        free = units - WITHOUT_SERIAL_YET.get(number, 0)
        for n in range(1, free + ALREADY_SOLD.get(number, 0) + 1):
            rows.append({"item_id": BASE + number, "serial": f"{code}-{n:04d}", "sold": n > free})
    return rows


def upgrade() -> None:
    products = op.create_table(
        "trial_products",
        sa.Column("item_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("code", sa.String(100), nullable=False, unique=True),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("ean", sa.String(13), nullable=False, unique=True),
        sa.Column("vat", sa.Numeric(4, 2), nullable=False),
        sa.Column("cost", sa.Numeric(18, 2), nullable=False),
        sa.Column("price", sa.Numeric(18, 2), nullable=False),
        sa.Column("units", sa.Integer(), nullable=True),
        sa.Column("needs_serial", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint(f"item_id >= {BASE + 1}", name="ck_trial_products_item_id"),
        sa.CheckConstraint("units >= 0", name="ck_trial_products_units"),
        sa.CheckConstraint("vat IN (10.5, 21)", name="ck_trial_products_vat"),
    )
    parts = op.create_table(
        "trial_product_parts",
        sa.Column(
            "item_id", sa.Integer(), sa.ForeignKey("trial_products.item_id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "part_item_id", sa.Integer(), sa.ForeignKey("trial_products.item_id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_trial_product_parts_quantity"),
        sa.CheckConstraint("part_item_id <> item_id", name="ck_trial_product_parts_not_itself"),
    )
    op.create_index("ix_trial_product_parts_part_item_id", "trial_product_parts", ["part_item_id"])
    serials = op.create_table(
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

    fields = ("item_id", "code", "name", "ean", "vat", "cost", "price", "units", "needs_serial")
    op.bulk_insert(products, [dict(zip(fields, (BASE + number, *rest))) for number, *rest in PRODUCTS])
    op.bulk_insert(parts, [{"item_id": BASE + pc, "part_item_id": BASE + part, "quantity": n} for pc, part, n in PARTS])
    op.bulk_insert(serials, _serials())

    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Usar productos de prueba',
                    'Elegir los productos de prueba (PRUEBA-) en una venta por fuera. Nunca van en una factura real',
                    'ventas_fuera', 22, false, NOW())
            ON CONFLICT (codigo) DO NOTHING
            """
        ),
        {"codigo": CODIGO},
    )
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO roles_permisos_base (rol_id, permiso_id)
            SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
            WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
            ON CONFLICT DO NOTHING
            """
        ),
        {"codigo": CODIGO},
    )


def downgrade() -> None:
    for table in ("usuarios_permisos_override", "roles_permisos_base"):
        op.get_bind().execute(
            sa.text(f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": CODIGO},
        )
    op.get_bind().execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": CODIGO})
    for table in ("product_serials", "trial_product_parts", "trial_products"):
        op.drop_table(table)
