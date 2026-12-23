"""ventas_fuera.enter_orders: the permission of the screen where a venta por fuera is entered in Pricing

Revision ID: 20270190_ventas_fuera_enter_orders
Revises: 20270189_ventas_pedidos
Create Date: 2026-12-23

odoo-migracion-plan, slice P5. Granted to ADMIN only while Odoo invoices in homologation. Seed only, no DDL. The
downgrade removes the code with every grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270190_ventas_fuera_enter_orders"
down_revision: Union[str, None] = "20270189_ventas_pedidos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISSION = "ventas_fuera.enter_orders"


def upgrade() -> None:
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
        {"codigo": PERMISSION},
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
        {"codigo": PERMISSION},
    )


def downgrade() -> None:
    for table in ("usuarios_permisos_override", "roles_permisos_base"):
        op.get_bind().execute(
            sa.text(f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": PERMISSION},
        )
    op.get_bind().execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": PERMISSION})
