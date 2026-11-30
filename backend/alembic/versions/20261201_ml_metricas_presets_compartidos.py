"""ml_metricas.presets_compartidos (create, edit and delete Métricas ML's shared presets)

Revision ID: 20261201_ml_metricas_presets_compartidos
Revises: 20261130_combo_componentes_cantidad_negativa
Create Date: 2026-11-30

Métricas ML keeps its column layout and presets in the Publicaciones ML tables (`ml_publicaciones_layouts`,
`ml_publicaciones_presets`, view `metricas`); its shared presets get their own permission, granted like
`ml_publicaciones.presets_compartidos` (`20261123_ml_publicaciones_presets`): to ADMIN; SUPERADMIN gets it
implicitly, anyone else through a per-user override. No table changes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261201_ml_metricas_presets_compartidos"
down_revision: Union[str, None] = "20261130_combo_componentes_cantidad_negativa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "ml_metricas.presets_compartidos",
    "nombre": "Gestionar presets compartidos de Métricas ML",
    "descripcion": "Crear, editar y borrar los presets de columnas y filtros compartidos de Métricas ML.",
    "categoria": "ventas_ml",
    "orden": 73,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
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
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
