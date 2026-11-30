"""notificacion_suscripciones: per user x tipo notification subscriptions + two permissions

Revision ID: 20261126_notificacion_suscripciones
Revises: 20261126_tactical_cobranza_adjuntos
Create Date: 2026-11-30

Owner L47/L48 (handoffs/notificaciones-gestor-tarea.md): a manager of which notification tipos each
user receives, behind a special permission so nobody drops a notification they must keep.

- Table `notificacion_suscripciones` stores overrides only; no row keeps today's recipients.
- `notificaciones.gestionar_propias`: change only your own subscriptions.
- `notificaciones.gestionar`: change anyone's subscriptions.
  Both critical, granted to the ADMIN role only; SUPERADMIN gets them implicitly; anyone else through a
  per-user override.
- Gabe's hardcoded always-receive for `compras.factura_cargada` (user id 3) becomes an explicit
  `recibir=true` row, so his behavior is unchanged once the code hardcode is gone.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261126_notificacion_suscripciones"
down_revision: Union[str, None] = "20261126_tactical_cobranza_adjuntos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISOS = [
    {
        "codigo": "notificaciones.gestionar_propias",
        "nombre": "Gestionar mis notificaciones",
        "descripcion": "Elegir qué tipos de notificación recibe uno mismo.",
        "categoria": "administracion",
        "orden": 90,
    },
    {
        "codigo": "notificaciones.gestionar",
        "nombre": "Gestionar notificaciones de cualquier usuario",
        "descripcion": "Elegir qué tipos de notificación recibe cualquier usuario.",
        "categoria": "administracion",
        "orden": 91,
    },
]

# The user who used to be hardcoded in compras_alertas_service.FACTURA_ALERTA_ALWAYS_USER_IDS.
GABE_USER_ID = 3
TIPO_FACTURA_CARGADA = "compras.factura_cargada"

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

_INSERT_GABE = sa.text("""
    INSERT INTO notificacion_suscripciones (user_id, tipo, recibir)
    SELECT u.id, :tipo, true FROM usuarios u WHERE u.id = :user_id
    ON CONFLICT DO NOTHING
""")

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    op.create_table(
        "notificacion_suscripciones",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tipo", sa.String(length=50), primary_key=True),
        sa.Column("recibir", sa.Boolean(), nullable=False),
        sa.Column("actualizado_por_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_notificacion_suscripciones_tipo", "notificacion_suscripciones", ["tipo"])
    conn = op.get_bind()
    for permiso in PERMISOS:
        conn.execute(_INSERT_PERMISO, permiso)
        conn.execute(_INSERT_ROL_PERMISO, {"codigo": permiso["codigo"]})
    conn.execute(_INSERT_GABE, {"tipo": TIPO_FACTURA_CARGADA, "user_id": GABE_USER_ID})


def downgrade() -> None:
    conn = op.get_bind()
    for permiso in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": permiso["codigo"]})
    op.drop_index("ix_notificacion_suscripciones_tipo", table_name="notificacion_suscripciones")
    op.drop_table("notificacion_suscripciones")
