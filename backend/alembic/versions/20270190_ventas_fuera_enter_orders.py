"""ventas_fuera.enter_orders: entering a venta por fuera in Pricing, its permission and how each price was typed

Revision ID: 20270190_ventas_fuera_enter_orders
Revises: 20270189_ventas_pedidos
Create Date: 2026-12-23

odoo-migracion-plan, slice P5.
- The permission, granted to ADMIN only while Odoo invoices in homologation.
- `ventas_pedido_lineas`: what was typed (with IVA, without it, a markup, or the line's share of the order's price),
  whether the line is fixed, and the cost and dollar rate of that moment.
- `precio_neto` goes from 6 to 10 decimals in both tables of lines, so that what was typed with IVA totals exactly.
Both tables are empty or almost: the screens that write them are not in use yet.

The downgrade removes the code with every grant and the columns, and rounds the prices back to 6 decimals.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270190_ventas_fuera_enter_orders"
down_revision: Union[str, None] = "20270189_ventas_pedidos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "ventas_fuera.enter_orders"
LINEAS = "ventas_pedido_lineas"
TABLAS_PRECIO = (LINEAS, "ventas_documento_lineas")
COLUMNAS = {
    "price_mode": "VARCHAR(16)",
    "price_entered": "NUMERIC(18, 6)",
    "price_fixed": "BOOLEAN NOT NULL DEFAULT false",
    "unit_cost": "NUMERIC(18, 6)",
    "unit_cost_rate": "NUMERIC(18, 6)",
}
CHECKS = {
    "ck_ventas_pedido_lineas_price_mode": "price_mode IS NULL OR price_mode IN "
    "('con_iva', 'sin_iva', 'markup', 'importe_con_iva', 'importe_sin_iva')",
    "ck_ventas_pedido_lineas_price_entered": "(price_mode IS NULL) = (price_entered IS NULL)",
}


def upgrade() -> None:
    for tabla in TABLAS_PRECIO:
        op.alter_column(tabla, "precio_neto", type_=sa.Numeric(22, 10), existing_nullable=False)
    for columna, tipo in COLUMNAS.items():
        op.execute(f"ALTER TABLE {LINEAS} ADD COLUMN IF NOT EXISTS {columna} {tipo}")
    for nombre, condicion in CHECKS.items():
        op.execute(f"ALTER TABLE {LINEAS} DROP CONSTRAINT IF EXISTS {nombre}")
        op.create_check_constraint(nombre, LINEAS, condicion)
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Cargar ventas por fuera',
                    'Cargar ventas por fuera en Pricing, con cliente, productos y precios. En pruebas: no factura',
                    'ventas_fuera', 20, true, NOW())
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
    for nombre in CHECKS:
        op.drop_constraint(nombre, LINEAS, type_="check")
    for columna in COLUMNAS:
        op.drop_column(LINEAS, columna)
    for tabla in TABLAS_PRECIO:
        op.alter_column(tabla, "precio_neto", type_=sa.Numeric(18, 6), existing_nullable=False)
    for table in ("usuarios_permisos_override", "roles_permisos_base"):
        op.get_bind().execute(
            sa.text(f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": CODIGO},
        )
    op.get_bind().execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": CODIGO})
