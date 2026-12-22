"""Seed permission integrations.ml_publicar_padron for the ML-Publicar padrón mirror.

Revision ID: 20270175_ml_publicar_padron
Revises: 20270171_mcp_primera_clasica_aprobacion
Create Date: 2026-12-21

Gates GET /api/integraciones/ml-publicar/padron. Granted to ADMIN, and to every role and user
that already holds integrations.ml_publicar_abm_refresh (the Coolify service user), so Publicar
keeps working without a manual grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270175_ml_publicar_padron"
down_revision: Union[str, None] = "20270171_mcp_primera_clasica_aprobacion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "integrations.ml_publicar_padron",
    "nombre": "ML-Publicar padrón",
    "descripcion": "Read the tb_item padrón mirror for ML-Publicar (no costs or prices)",
    "categoria": "integraciones",
    "orden": 101,
    "es_critico": True,
}
ABM_CODIGO = "integrations.ml_publicar_abm_refresh"

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")
_GRANT_ADMIN = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")
_COPY_ROLE_GRANTS = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT rpb.rol_id, new_p.id
    FROM roles_permisos_base rpb
    JOIN permisos abm_p ON abm_p.id = rpb.permiso_id AND abm_p.codigo = :abm
    CROSS JOIN permisos new_p
    WHERE new_p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")
_COPY_USER_GRANTS = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT o.usuario_id, new_p.id, TRUE, 'ML-Publicar padron: same service user as ABM refresh', NOW()
    FROM usuarios_permisos_override o
    JOIN permisos abm_p ON abm_p.id = o.permiso_id AND abm_p.codigo = :abm
    CROSS JOIN permisos new_p
    WHERE new_p.codigo = :codigo AND o.concedido IS TRUE
    ON CONFLICT (usuario_id, permiso_id) DO NOTHING
""")
_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    conn = op.get_bind()
    params = {"codigo": PERMISO["codigo"], "abm": ABM_CODIGO}
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_GRANT_ADMIN, {"codigo": PERMISO["codigo"]})
    conn.execute(_COPY_ROLE_GRANTS, params)
    conn.execute(_COPY_USER_GRANTS, params)


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
