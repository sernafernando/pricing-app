"""Seed permission integrations.ml_publicar_abm_refresh for ML-Publicar ABM refresh.

Revision ID: 20270161_ml_publicar_abm
Revises: 20270160_commission_groups_sequence
Create Date: 2026-12-18

Gates POST /api/integraciones/ml-publicar/abm/refresh. Granted to ADMIN by default;
assign to the Coolify service user via role or usuario_permiso_override.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270161_ml_publicar_abm"
down_revision: Union[str, None] = "20270160_commission_groups_sequence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "integrations.ml_publicar_abm_refresh",
    "nombre": "ML-Publicar ABM refresh",
    "descripcion": "On-demand GBP ABM refresh for ML-Publicar (scriptItem + live price lists)",
    "categoria": "integraciones",
    "orden": 100,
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
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol": rol, "codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
