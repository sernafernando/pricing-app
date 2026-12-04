"""whatsapp.ver: read the WhatsApp chats in the Pricing inbox

Revision ID: 20270101_whatsapp_ver_permiso
Revises: 20261231_clientes_escuchar_llamadas_permiso
Create Date: 2026-12-03

WAHA bandeja B1 (handoffs/waha-etapa1-tarea.md L7 Q3: "por ahora ponelo con un permiso y después definimos"): the
inbox lists the stored chats and their texts only with this NEW permission, granted to ADMIN only, like
`whatsapp.vincular` and `whatsapp.config` (category `whatsapp`, which #2459 added). Seed only, no DDL. Who else reads
which chats (a vendedor his customers', owner L7/L9) is decided later.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270101_whatsapp_ver_permiso"
down_revision: Union[str, None] = "20261231_clientes_escuchar_llamadas_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "whatsapp.ver",
    "nombre": "Ver chats de WhatsApp",
    "descripcion": (
        "Ver la bandeja de WhatsApp de Pricing: los chats de los teléfonos conectados, sus mensajes, el cliente "
        "vinculado y su vendedor. Solo lectura: desde Pricing no se envían mensajes."
    ),
    "categoria": "whatsapp",
    "orden": 89,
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
