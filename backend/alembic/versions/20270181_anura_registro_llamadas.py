"""The full call log ("Llamadas"): its permission and the daily check against Anura.

Revision ID: 20270181_anura_registro_llamadas
Revises: 20270177_ml_coupon_seed_used
Create Date: 2026-12-23

- `clientes.ver_registro_llamadas`, for ADMIN and SUPERADMIN only (owner 23/12; the owner assigns the rest). Hearing a
  recording still needs `clientes.escuchar_llamadas`.
- `anura_control_diario`: one row per finished day, Anura's own count against ours, and the failed tries.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270181_anura_registro_llamadas"
down_revision: Union[str, None] = "20270177_ml_coupon_seed_used"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "clientes.ver_registro_llamadas",
    "nombre": "Ver el registro completo de llamadas",
    "descripcion": (
        "Abrir CRM → Llamadas: todas las llamadas de Anura (entrantes, salientes e internas), quién las hizo o "
        "atendió, con quién y cuánto duraron, y exportarlas a Excel. Escuchar una grabación pide además «Escuchar "
        "grabaciones de llamadas de clientes»."
    ),
    "categoria": "clientes",
    "orden": 85,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, true, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo IN ('ADMIN', 'SUPERADMIN') AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    op.create_table(
        "anura_control_diario",
        sa.Column("dia", sa.Date(), primary_key=True),
        sa.Column("anura", sa.Integer(), nullable=True),
        sa.Column("internas", sa.Integer(), nullable=True),
        sa.Column("nuestras", sa.Integer(), nullable=False),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("listo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("controlado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
    op.drop_table("anura_control_diario")
