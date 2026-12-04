"""ventas por fuera visibility: cost and markup as permissions of their own

Revision ID: 20261231_ventas_fuera_visibilidad
Revises: 20261231_clientes_escuchar_llamadas_permiso
Create Date: 2026-12-03

metricas-vendedor-scope S3 (owner L2: "ganancia, margen y markup es lo que tiene que estar también seccionado"):
`ventas_fuera.ver_ganancia` becomes the Total Gauss $ only, and cost and markup get their own codes. Defaults ADMIN and
GERENTE (sellers none). The transition keeps the profit view: both go to every role that has `ver_ganancia` (it
covered them) and every user override of it is copied as it is (granted or denied). By design (S3) a user with
`ventas_fuera.ver_metricas_pdf` but none of these stops seeing the cost on the operations list and `/operaciones`
(it was ungated there); in prod on 03/12 every role with `ver_metricas_pdf` also held `ver_ganancia` (SUPERADMIN
holds every code), so no one loses it.
`ver_ganancia`'s own grants are untouched. "See every salesperson" (S2) and "margen" (owner question Q1) come with the
code that enforces them. Seed only (no DDL). The downgrade removes the two codes with every grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261231_ventas_fuera_visibilidad"
down_revision: Union[str, None] = "20261231_clientes_escuchar_llamadas_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GANANCIA = "ventas_fuera.ver_ganancia"
DEFAULTS = ("ADMIN", "GERENTE")

# (permission, the existing code whose holders keep it)
PERMISOS = [
    (
        {
            "codigo": "ventas_fuera.ver_costo",
            "nombre": "Ver el costo de las ventas por fuera",
            "descripcion": (
                "Ver el costo (Costo D o Costo, y el costo cargado a mano) de las ventas por fuera en Métricas, el "
                "listado de operaciones, el CSV y el MCP."
            ),
            "orden": 28,
        },
        GANANCIA,
    ),
    (
        {
            "codigo": "ventas_fuera.ver_markup",
            "nombre": "Ver el markup de las ventas por fuera",
            "descripcion": (
                "Ver el markup % (ganancia sobre el costo) de las ventas por fuera en Métricas, el listado de "
                "operaciones, el CSV y el MCP, y ordenar o filtrar por él."
            ),
            "orden": 29,
        },
        GANANCIA,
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
    for permiso, origen in PERMISOS:
        conn.execute(_INSERT_PERMISO, permiso)
        conn.execute(_INSERT_DEFAULTS, {"roles": list(DEFAULTS), "codigo": permiso["codigo"]})
        conn.execute(_INSERT_ROLES_DE, {"origen": origen, "codigo": permiso["codigo"]})
        conn.execute(_INSERT_OVERRIDES_DE, {"origen": origen, "codigo": permiso["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for permiso, _ in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": permiso["codigo"]})
