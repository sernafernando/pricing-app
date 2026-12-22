"""MCP first Clásica load: plans that need an approval + the permission to approve them.

Adds to mcp_write_plans `requiere_aprobacion`, `aprobado_por_id`, `aprobado_at`, and the permission
`mcp.aprobar_primera_clasica`, granted to the ADMIN role (owner 22/12: "daselo al rol admin"; SUPERADMIN implicit).
Approving is a human click in the app (Acciones IA -> Por aprobar), never an MCP tool.

Revision ID: 20270171_mcp_primera_clasica_aprobacion
Revises: 20270168_clasica_unchanged_days
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270171_mcp_primera_clasica_aprobacion"
down_revision: Union[str, None] = "20270168_clasica_unchanged_days"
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

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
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
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
    op.drop_index("ix_mcp_write_plans_aprobado_por_id", table_name="mcp_write_plans")
    op.drop_column("mcp_write_plans", "aprobado_at")
    op.drop_column("mcp_write_plans", "aprobado_por_id")
    op.drop_column("mcp_write_plans", "requiere_aprobacion")
