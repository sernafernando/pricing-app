"""The GBP web-service user of each seller, and the admin-only permission that loads them.

Revision ID: 20270147_gbp_ws_vendedores
Revises: 20270145_mail_borrados
Create Date: 2026-12-16

handoffs/odd/tasks/gbp-ws-vendedores.md (owner decisions on option D). GBP gives each new customer the seller of the
cliente base of the WS user that creates it, so Pricing keeps one WS user per seller and creates each customer with
the user of its seller. Temporary until customers move to Odoo.

- `gbp_ws_vendedores`: one row per seller (`sm_id`, unique) with its WS user (unique: one cliente base = one seller).
  The password is a Fernet token (`GBP_WS_CREDENTIALS_KEYS`), never plaintext.
- `gbp.ws_vendedores`: load and test those users. Granted to ADMIN only; SUPERADMIN holds it implicitly.

Planned after 20270146_mail_carpetas: while that one is not on main this chains on main's head, and it moves on top
of it when both meet.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270147_gbp_ws_vendedores"
down_revision: Union[str, None] = "20270145_mail_borrados"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "gbp_ws_vendedores"
PERMISO = {
    "codigo": "gbp.ws_vendedores",
    "nombre": "Usuarios de GBP por vendedor",
    "descripcion": "Cargar y probar el usuario del web service de GBP de cada vendedor, con su contraseña",
    "categoria": "configuracion",
    "orden": 90,
    "es_critico": True,
}
ROLES = ("ADMIN",)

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
    op.create_table(
        TABLA,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sm_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("usuario", sa.String(100), nullable=False, unique=True),
        sa.Column("password_cifrada", sa.LargeBinary(), nullable=False),
        sa.Column("activo", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("probado_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_error", sa.String(300), nullable=True),
        sa.Column("creado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol": rol, "codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
    op.drop_table(TABLA)
