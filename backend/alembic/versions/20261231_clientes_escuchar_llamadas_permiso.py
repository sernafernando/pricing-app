"""clientes.escuchar_llamadas: listen to an Anura call recording from the customer panel

Revision ID: 20261231_clientes_escuchar_llamadas_permiso
Revises: 20261230_usuarios_vendedor_gbp (#2461)
Create Date: 2026-12-03

Anura stage 2 (handoffs/anura-etapa1-tarea.md S8): playing a recorded call needs this NEW permission, granted to
ADMIN only (security call of the spec: no user grants). Every play is audited in `auditoria` (VARCHAR `tipo_accion`,
no DDL). Seed only, same pattern as `20261211_clientes_contacto_vendedor` (category `clientes`, which it added).

Merge order: #2459 (whatsapp_vinculos) -> #2460 (ventas_fuera_operaciones_gbp) -> #2461 (usuarios_vendedor_gbp) -> this one.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261231_clientes_escuchar_llamadas_permiso"
down_revision: Union[str, None] = "20261230_usuarios_vendedor_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "clientes.escuchar_llamadas",
    "nombre": "Escuchar grabaciones de llamadas de clientes",
    "descripcion": (
        "Reproducir desde la ficha del cliente (vista Clientes) la grabación de una llamada de Anura. "
        "La grabación no se guarda en Pricing y cada reproducción queda en la auditoría con usuario, fecha y llamada."
    ),
    "categoria": "clientes",
    "orden": 84,
}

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
