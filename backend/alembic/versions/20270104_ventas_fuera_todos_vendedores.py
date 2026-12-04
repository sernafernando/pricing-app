"""ventas por fuera: see every salesperson as a permission of its own

Revision ID: 20270104_ventas_fuera_todos_vendedores
Revises: 20270103_ventas_fuera_visibilidad
Create Date: 2026-12-04

metricas-vendedor-scope S2 (verbatim): "Each seller sees ONLY their own metrics. A Pricing user linked to a GBP
seller (#2461 usuarios.sm_id) who lacks the "see all sellers" permission is forced, on the backend, to their own
sm_id." `ventas_fuera.ver_todos_vendedores` is that permission. Defaults ADMIN and GERENTE (sellers none). The
transition keeps what everyone sees today: it goes to every role holding `ventas_fuera.ver_metricas_pdf` (Métricas,
the operations list) or `ventas_fuera.ver_dashboard` (the old por fuera dashboard, scoped the same way), and every user
override of them is copied as it is (granted or denied; `ver_metricas_pdf`'s wins when a user has both). In prod on
03/12 `ver_metricas_pdf` was ADMIN, GERENTE, PRICING and SUPERADMIN, with no overrides. Seed only (no DDL). The downgrade removes the code with every grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270104_ventas_fuera_todos_vendedores"
down_revision: Union[str, None] = "20270103_ventas_fuera_visibilidad"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VER = "ventas_fuera.ver_metricas_pdf"
DASHBOARD = "ventas_fuera.ver_dashboard"
DEFAULTS = ("ADMIN", "GERENTE")

# (permission, the existing codes whose holders keep it)
PERMISOS = [
    (
        {
            "codigo": "ventas_fuera.ver_todos_vendedores",
            "nombre": "Ver las ventas por fuera de todos los vendedores",
            "descripcion": (
                "Ver las ventas por fuera de todos los vendedores en Métricas, el listado de operaciones, el CSV, el "
                "MCP y el dashboard de ventas por fuera. Sin este permiso, el usuario ve solo las de su vendedor de "
                "GBP (Admin > Usuarios), y nada si no tiene uno vinculado."
            ),
            "orden": 30,
        },
        (VER, DASHBOARD),
    ),
]

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, 'ventas_fuera', :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_DEFAULTS = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo IN :roles AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("roles", expanding=True))

_INSERT_ROLES_DE = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT origen.rol_id, nuevo.id
    FROM roles_permisos_base origen
    JOIN permisos p_origen ON p_origen.id = origen.permiso_id AND p_origen.codigo = :origen
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

_INSERT_OVERRIDES_DE = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, otorgado_por_id, motivo, created_at)
    SELECT origen.usuario_id, nuevo.id, origen.concedido, origen.otorgado_por_id,
           'Copiado de ' || :origen || ' (metricas-vendedor-scope)', NOW()
    FROM usuarios_permisos_override origen
    JOIN permisos p_origen ON p_origen.id = origen.permiso_id AND p_origen.codigo = :origen
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo
    ON CONFLICT (usuario_id, permiso_id) DO NOTHING
""")

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    conn = op.get_bind()
    for permiso, origenes in PERMISOS:
        conn.execute(_INSERT_PERMISO, permiso)
        conn.execute(_INSERT_DEFAULTS, {"roles": list(DEFAULTS), "codigo": permiso["codigo"]})
        for origen in origenes:
            conn.execute(_INSERT_ROLES_DE, {"origen": origen, "codigo": permiso["codigo"]})
            conn.execute(_INSERT_OVERRIDES_DE, {"origen": origen, "codigo": permiso["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for permiso, _ in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": permiso["codigo"]})
