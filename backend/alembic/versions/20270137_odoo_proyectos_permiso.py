"""permission odoo.proyectos: create Odoo projects, choose who sees them, edit their stages

Revision ID: 20270137_odoo_proyectos_permiso
Revises: 20270133_anura_cuenta_atendio (release chain: 0133 Anura -> 0137 proyectos -> 0134/0135/0136 mail)
Create Date: 2026-12-14

Owner 14/12: whoever holds `odoo.proyectos` creates task projects in Odoo with his OWN key, picks the members that
see each project (Odoo `privacy_visibility = followers`) and renames, adds or reorders its stages. His Odoo twin gets
`project.group_project_manager` on the next sync. Seeded for ADMIN only: an admin grants it to whoever should have it.

Seed only: no existing data changes. The downgrade removes the permission with any grant made later.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270137_odoo_proyectos_permiso"
down_revision: Union[str, None] = "20270133_anura_cuenta_atendio"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "odoo.proyectos",
    "nombre": "Administrar proyectos de Odoo",
    "descripcion": "Crear proyectos de tareas en Odoo, elegir quién los ve y editar sus etapas.",
    "categoria": "odoo",
    "orden": 30,
    "es_critico": False,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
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
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
