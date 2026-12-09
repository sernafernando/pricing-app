"""WhatsApp folders and flags (handoffs/whatsapp-carpetas-plan.md, owner L6-L8):
- personal folders, one folder per chat per user (no row = the inbox);
- personal flags (`usuario_id` set) and global flags (`usuario_id` NULL), plus the flags put on chats;
- the four default global flags;
- `whatsapp.etiquetas_globales` (ADMIN: create, edit and delete global flags). The owner grants it to more users as an
  override from the permissions screen.

New tables only; no existing data changes.

Revision ID: 20270113_whatsapp_carpetas
Revises: 20270112_whatsapp_derivaciones (vpfdiseno's W4, merges first)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270113_whatsapp_carpetas"
down_revision: Union[str, None] = "20270112_whatsapp_derivaciones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLORES = ("rojo", "naranja", "amarillo", "verde", "azul", "violeta", "gris")
DEFAULTS = (("Urgente", "rojo"), ("Para cotizar", "amarillo"), ("Seguimiento", "azul"), ("Postventa", "violeta"))
PERMISO = {
    "codigo": "whatsapp.etiquetas_globales",
    "nombre": "Crear etiquetas globales de WhatsApp",
    "descripcion": "Crear, cambiar y borrar las etiquetas de WhatsApp que ve todo el equipo. Las etiquetas personales "
    "las crea cualquiera con acceso a WhatsApp.",
    "orden": 92,
}
ROLES = ("ADMIN",)

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, 'whatsapp', :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")
_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = :rol_codigo AND p.codigo = :permiso_codigo
    ON CONFLICT DO NOTHING
""")
_INSERT_DEFAULT = sa.text("INSERT INTO whatsapp_etiquetas (nombre, color) VALUES (:nombre, :color)")
_DELETE_ROLES_PERMISOS_BASE = sa.text(
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"
)
_DELETE_USUARIOS_PERMISOS_OVERRIDE = sa.text(
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"
)
_DELETE_PERMISO = sa.text("DELETE FROM permisos WHERE codigo = :codigo")


def upgrade() -> None:
    op.create_table(
        "whatsapp_carpetas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("nombre", sa.String(40), nullable=False),
        sa.Column("orden", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "uq_whatsapp_carpetas_usuario_nombre",
        "whatsapp_carpetas",
        ["usuario_id", sa.text("lower(nombre)")],
        unique=True,
    )
    op.create_table(
        "whatsapp_chat_carpeta",
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "carpeta_id",
            sa.Integer(),
            sa.ForeignKey("whatsapp_carpetas.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("movido_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_whatsapp_chat_carpeta_carpeta_id", "whatsapp_chat_carpeta", ["carpeta_id"])
    op.create_table(
        "whatsapp_etiquetas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True),
        sa.Column("nombre", sa.String(40), nullable=False),
        sa.Column("color", sa.String(10), nullable=False),
        sa.Column("creado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(f"color IN {COLORES}", name="ck_whatsapp_etiquetas_color"),
    )
    op.create_index(
        "uq_whatsapp_etiquetas_global_nombre",
        "whatsapp_etiquetas",
        [sa.text("lower(nombre)")],
        unique=True,
        postgresql_where=sa.text("usuario_id IS NULL"),
    )
    op.create_index(
        "uq_whatsapp_etiquetas_personal_nombre",
        "whatsapp_etiquetas",
        ["usuario_id", sa.text("lower(nombre)")],
        unique=True,
        postgresql_where=sa.text("usuario_id IS NOT NULL"),
    )
    op.create_table(
        "whatsapp_chat_etiquetas",
        sa.Column("chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "etiqueta_id",
            sa.Integer(),
            sa.ForeignKey("whatsapp_etiquetas.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("puesto_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("puesto_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_whatsapp_chat_etiquetas_etiqueta_id", "whatsapp_chat_etiquetas", ["etiqueta_id"])

    conn = op.get_bind()
    for nombre, color in DEFAULTS:
        conn.execute(_INSERT_DEFAULT, {"nombre": nombre, "color": color})
    conn.execute(_INSERT_PERMISO, PERMISO)
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    codigo = PERMISO["codigo"]
    conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
    conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
    conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    op.drop_table("whatsapp_chat_etiquetas")
    op.drop_table("whatsapp_etiquetas")
    op.drop_table("whatsapp_chat_carpeta")
    op.drop_table("whatsapp_carpetas")
