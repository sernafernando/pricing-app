"""tienda.presets_compartidos (create, edit and delete Tienda's shared presets)

Revision ID: 20261202_tienda_presets_compartidos
Revises: 20261202_tactical_tiendas_ml
Create Date: 2026-12-02

Tienda keeps its column layout and presets in the Publicaciones ML tables (`ml_publicaciones_layouts`,
`ml_publicaciones_presets`, view `tienda`), like Métricas ML (`20261201_ml_metricas_presets_compartidos`). Its shared
presets get their own permission, granted to ADMIN, PRICING and GERENTE (owner, handoffs/tienda-a-pubml-tarea.md L2
Q1: shared views by Pricing and Gerencia, Ventas only its own); SUPERADMIN gets it implicitly, anyone else through a
per-user override. No table changes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261202_tienda_presets_compartidos"
down_revision: Union[str, None] = "20261202_tactical_tiendas_ml"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "tienda.presets_compartidos",
    "nombre": "Gestionar vistas compartidas de Tienda",
    "descripcion": "Crear, editar y borrar las vistas de columnas y filtros compartidas de Tienda.",
    "categoria": "productos",
    "orden": 44,
}

ROLES = ("ADMIN", "PRICING", "GERENTE")

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = :rol AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol": rol, "codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
