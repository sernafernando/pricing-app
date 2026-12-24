"""ventas_fuera.issue_invoices: invoicing a venta por fuera from Pricing

Revision ID: 20270194_ventas_fuera_invoices
Revises: 20270193_odoo_clientes_all
Create Date: 2026-12-24

odoo-roadmap track C, P6. All of it is added, nothing that exists changes.
- The permission, granted to ADMIN only while Odoo invoices in homologation. `enter_orders` does not include it.
- `ventas_pedidos.request_key`: the page's own key of a new sale, so a lost answer does not save it twice.
- `ventas_documentos.credit_reason`: why a credit note was made. It is needed to send the note again.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270194_ventas_fuera_invoices"
down_revision: Union[str, None] = "20270193_odoo_clientes_all"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "ventas_fuera.issue_invoices"
UNICA = "uq_ventas_pedidos_request_key"


def upgrade() -> None:
    op.execute("ALTER TABLE ventas_pedidos ADD COLUMN IF NOT EXISTS request_key UUID")
    op.execute(f"ALTER TABLE ventas_pedidos DROP CONSTRAINT IF EXISTS {UNICA}")
    op.create_unique_constraint(UNICA, "ventas_pedidos", ["request_key"])
    op.execute("ALTER TABLE ventas_documentos ADD COLUMN IF NOT EXISTS credit_reason VARCHAR(200)")
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Facturar ventas por fuera',
                    'Emitir facturas y notas de crédito de las ventas por fuera. En pruebas: ARCA homologación',
                    'ventas_fuera', 21, true, NOW())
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
    op.drop_column("ventas_documentos", "credit_reason")
    op.drop_constraint(UNICA, "ventas_pedidos", type_="unique")
    op.drop_column("ventas_pedidos", "request_key")
    for table in ("usuarios_permisos_override", "roles_permisos_base"):
        op.get_bind().execute(
            sa.text(f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": CODIGO},
        )
    op.get_bind().execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": CODIGO})
