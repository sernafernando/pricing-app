"""permission clientes.crear and table clientes_altas_en_curso: create customers from Pricing (GBP first, then Odoo)

Revision ID: 20270142_clientes_crear_permiso
Revises: 20270141_odoo_clientes
Create Date: 2026-12-15

Cargador de clientes S1: sellers and administración create customers. Seeded for the VENTAS and ADMIN roles (there is
no separate administración role); an admin grants or removes it per role or per user like any other permission.
SUPERADMIN passes every check implicitly. The downgrade removes the permission with any grant made later.

It also creates the NEW, empty table `clientes_altas_en_curso` (S11, S12): one row per document while a create is in
progress, or while GBP's lost answer is being confirmed by the `odoo.clientes` worker. No existing data changes. The
downgrade drops the table.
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


TABLA = "clientes_altas_en_curso"


def upgrade() -> None:
    conn = op.get_bind()
    if not sa.inspect(conn).has_table(TABLA):
        op.create_table(
            TABLA,
            sa.Column("documento", sa.String(20), primary_key=True),
            sa.Column("estado", sa.String(10), nullable=False, server_default="en_curso"),
            sa.Column("datos", sa.JSON(), nullable=False),
            sa.Column(
                "creado_por_usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("actualizado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("proximo_intento_el", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ultimo_error", sa.String(300), nullable=True),
            sa.CheckConstraint("estado IN ('en_curso', 'incierto')", name="ck_clientes_altas_en_curso_estado"),
        )
        op.create_index("ix_clientes_altas_en_curso_proximo_intento_el", TABLA, ["proximo_intento_el"])
    conn.execute(_INSERT_PERMISO, PERMISO)
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol": rol, "codigo": PERMISO["codigo"]})


def downgrade() -> None:
    op.drop_index("ix_clientes_altas_en_curso_proximo_intento_el", table_name=TABLA)
    op.drop_table(TABLA)
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
