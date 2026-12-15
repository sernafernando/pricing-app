"""permission clientes.crear: create customers from Pricing (GBP first, then Odoo with the same number)

Revision ID: 20270142_clientes_crear_permiso
Revises: 20270141_odoo_clientes
Create Date: 2026-12-15

Cargador de clientes S1: sellers and administración create customers. Seeded for the VENTAS and ADMIN roles (there is
no separate administración role); an admin grants or removes it per role or per user like any other permission.
SUPERADMIN passes every check implicitly. Seed only: no existing data changes. The downgrade removes the permission
with any grant made later.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270142_clientes_crear_permiso"
down_revision: Union[str, None] = "20270141_odoo_clientes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "clientes.crear",
    "nombre": "Crear clientes",
    "descripcion": "Dar de alta clientes nuevos (se crean en GBP y en Odoo con el mismo número).",
    "categoria": "clientes",
    "orden": 72,
    "es_critico": False,
}
ROLES = ("VENTAS", "ADMIN")

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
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
