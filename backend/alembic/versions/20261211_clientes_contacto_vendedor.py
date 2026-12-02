"""Pricing-side customer data (vpf-vendedores-multi PR3; owner L7, WAHA L10/L14): `clientes_contactos` (phones and
emails added when GBP lacks them, or from a linked WhatsApp chat) and `cliente_vendedor` (the vendedor assigned in
Pricing to a customer whose GBP vendedor is generic or empty), plus their permissions `clientes.editar_contacto` and
`clientes.asignar_vendedor` (ADMIN). Our own tables: GBP is never written.

Revision ID: 20261211_clientes_contacto_vendedor
Revises: 20261210_whatsapp_messages (#2448)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261211_clientes_contacto_vendedor"
down_revision: Union[str, None] = "20261210_whatsapp_messages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (codigo, nombre, descripcion, categoria, orden, es_critico)
PERMISOS = [
    (
        "clientes.editar_contacto",
        "Agregar teléfonos y emails de clientes",
        "Agregar o quitar teléfonos y emails de un cliente desde la vista Clientes. Se guardan en Pricing, nunca en "
        "GBP; el dato de GBP se sigue mostrando primero. Cada cambio queda auditado.",
        "clientes",
        82,
        False,
    ),
    (
        "clientes.asignar_vendedor",
        "Asignar vendedor a clientes",
        "Asignar en Pricing el vendedor de un cliente cuyo vendedor en GBP es genérico (Vendedor ML, Vendedor Web, "
        "VENDEDOR TN) o está vacío. Nunca modifica GBP. Cada cambio queda auditado.",
        "clientes",
        83,
        False,
    ),
]

ROL_PERMISOS = {"ADMIN": [p[0] for p in PERMISOS]}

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
    op.create_table(
        "clientes_contactos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cust_id", sa.Integer(), nullable=False),
        sa.Column("tipo", sa.String(16), nullable=False),
        sa.Column("valor", sa.String(200), nullable=False),
        sa.Column("valor_normalizado", sa.String(200), nullable=False),
        sa.Column("fuente", sa.String(16), nullable=False),
        sa.Column("creado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("borrado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("borrado_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("tipo IN ('telefono', 'email')", name="ck_clientes_contactos_tipo"),
        sa.CheckConstraint("fuente IN ('manual', 'whatsapp')", name="ck_clientes_contactos_fuente"),
    )
    op.create_index("ix_clientes_contactos_cust_id", "clientes_contactos", ["cust_id"])
    op.create_index("ix_clientes_contactos_creado_por", "clientes_contactos", ["creado_por"])
    op.create_index("ix_clientes_contactos_borrado_por", "clientes_contactos", ["borrado_por"])
    op.create_index(
        "uq_clientes_contactos_activo",
        "clientes_contactos",
        ["cust_id", "tipo", "valor_normalizado"],
        unique=True,
        postgresql_where=sa.text("borrado_at IS NULL"),
    )
    op.create_table(
        "cliente_vendedor",
        sa.Column("cust_id", sa.Integer(), primary_key=True),
        sa.Column("sm_id", sa.Integer(), nullable=False),
        sa.Column("asignado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("asignado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_cliente_vendedor_asignado_por", "cliente_vendedor", ["asignado_por"])

    conn = op.get_bind()
    for codigo, nombre, descripcion, categoria, orden, es_critico in PERMISOS:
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
    for rol, codigos in ROL_PERMISOS.items():
        for codigo in codigos:
            conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": codigo})


def downgrade() -> None:
    conn = op.get_bind()
    for codigo, *_ in PERMISOS:
        conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
        conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
        conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    op.drop_table("cliente_vendedor")
    op.drop_table("clientes_contactos")
