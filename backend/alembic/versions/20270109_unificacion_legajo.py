"""Legajo unification (D4 CRM PR 1a, owner 09/12): the Anura extension hangs from the legajo
(`rrhh_empleados.anura_cuenta_id`, one legajo per extension), plus the permission `rrhh.unificar` (ADMIN) to assign a
legajo's GBP seller, company WhatsApp numbers and Anura extension in one place. Adds a nullable column and a unique
index; no existing data changes.

Revision ID: 20270109_unificacion_legajo
Revises: 20270108_whatsapp_envios (vpfdiseno's W1, merges first)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270109_unificacion_legajo"
# The owner's priority is WhatsApp sending first: W1 (`20270108_whatsapp_envios`) merges before this one.
down_revision: Union[str, None] = "20270108_whatsapp_envios"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = (
    "rrhh.unificar",
    "Asignar vendedor, WhatsApp e interno de Anura al legajo",
    "Elegir en el legajo qué vendedor de GBP es el empleado, qué números de WhatsApp de la empresa son suyos y cuál "
    "es su interno de Anura. Define sus clientes, sus líneas y sus llamadas. Cada cambio queda en el historial del "
    "legajo.",
    "rrhh",
    60,
    False,
)
ROLES = ("ADMIN",)
INDEX = "ix_rrhh_empleados_anura_cuenta_id"  # the name the model's index=True, unique=True gives it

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
    op.add_column("rrhh_empleados", sa.Column("anura_cuenta_id", sa.BigInteger(), nullable=True))
    op.create_index(INDEX, "rrhh_empleados", ["anura_cuenta_id"], unique=True)
    codigo, nombre, descripcion, categoria, orden, es_critico = PERMISO
    conn = op.get_bind()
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
    for rol in ROLES:
        conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": codigo})


def downgrade() -> None:
    conn = op.get_bind()
    codigo = PERMISO[0]
    conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
    conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
    conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    op.drop_index(INDEX, table_name="rrhh_empleados")
    op.drop_column("rrhh_empleados", "anura_cuenta_id")
