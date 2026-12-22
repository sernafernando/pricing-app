"""MCP first Clásica load: plans that need an approval + the permission to approve them.

Adds to mcp_write_plans `requiere_aprobacion`, `aprobado_por_id`, `aprobado_at`, and the permission
`mcp.aprobar_primera_clasica`. The permission is NOT seeded to any role: only SUPERADMIN (implicit) holds it, so the
person who proposes the first load from an AI (an ADMIN) cannot approve it; the owner may grant it per user.

Revision ID: 20270169_mcp_primera_clasica_aprobacion
Revises: 20270165_tn_orders_mirror_bigint
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270169_mcp_primera_clasica_aprobacion"
down_revision: Union[str, None] = "20270165_tn_orders_mirror_bigint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "mcp.aprobar_primera_clasica",
    "nombre": "Aprobar primera carga de Clásica pedida por IA (MCP)",
    "descripcion": (
        "Aprobar en Acciones IA los planes de primera carga del precio Clásica (productos con costo y sin Clásica) "
        "que propone otra persona desde un cliente de IA. Sin esta aprobación el plan no se aplica."
    ),
    "categoria": "administracion",
    "orden": 72,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, true, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    op.add_column(
        "mcp_write_plans",
        sa.Column("requiere_aprobacion", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "mcp_write_plans",
        sa.Column("aprobado_por_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("mcp_write_plans", sa.Column("aprobado_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_mcp_write_plans_aprobado_por_id", "mcp_write_plans", ["aprobado_por_id"])
    op.get_bind().execute(_INSERT_PERMISO, PERMISO)


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
    op.drop_index("ix_mcp_write_plans_aprobado_por_id", table_name="mcp_write_plans")
    op.drop_column("mcp_write_plans", "aprobado_at")
    op.drop_column("mcp_write_plans", "aprobado_por_id")
    op.drop_column("mcp_write_plans", "requiere_aprobacion")
