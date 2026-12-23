"""Pricing user <-> GBP vendedor (usuario-vendedor S1): `usuarios.sm_id`, the company 1 `tb_salesman` a user is (for
"mis clientes" and the WhatsApp "Míos"), plus its permission `usuarios.vincular_vendedor` (ADMIN). Our own column:
GBP is never written. Adds a nullable column; no existing data changes.

Revision ID: 20261230_usuarios_vendedor_gbp
Revises: 20261222_ventas_fuera_operaciones_gbp (#2460)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261230_usuarios_vendedor_gbp"
down_revision: Union[str, None] = "20261222_ventas_fuera_operaciones_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = (
    "usuarios.vincular_vendedor",
    "Vincular usuarios con vendedores de GBP",
    "Elegir en Admin > Usuarios qué vendedor de GBP es cada usuario de Pricing (o quitarlo). Define sus clientes en "
    '"Mis clientes". Nunca modifica GBP. Cada cambio queda auditado.',
    "administracion",
    60,
    False,
)
ROLES = ("ADMIN",)

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id
    FROM roles r
    CROSS JOIN permisos p
    WHERE r.codigo = :rol_codigo
      AND p.codigo = :permiso_codigo
    ON CONFLICT DO NOTHING
""")

_DELETE_ROLES_PERMISOS_BASE = sa.text("""
    DELETE FROM roles_permisos_base
    WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)
""")

_DELETE_USUARIOS_PERMISOS_OVERRIDE = sa.text("""
    DELETE FROM usuarios_permisos_override
    WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)
""")

_DELETE_PERMISO = sa.text("DELETE FROM permisos WHERE codigo = :codigo")


def upgrade() -> None:
    op.add_column("usuarios", sa.Column("sm_id", sa.Integer(), nullable=True))
    op.create_index("ix_usuarios_sm_id", "usuarios", ["sm_id"])
    codigo, nombre, descripcion, categoria, orden, es_critico = PERMISO
    conn = op.get_bind()
    conn.execute(
        _INSERT_PERMISO,
        {
            "codigo": codigo,
            "nombre": nombre,
            "descripcion": descripcion,
            "categoria": categoria,
            "orden": orden,
            "es_critico": es_critico,
        },
    )
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": codigo})


def downgrade() -> None:
    conn = op.get_bind()
    codigo = PERMISO[0]
    conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
    conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
    conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    op.drop_index("ix_usuarios_sm_id", table_name="usuarios")
    op.drop_column("usuarios", "sm_id")
