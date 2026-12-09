"""CRM D4a daily activity (D4 CRM PR 2a, handoffs/crm-d4-plan.md §7): Daniela's ACTIVIDAD_DIARIA sheet as the table
`crm_actividad_diaria` (one row per seller and day, segment CF/CORPO, non-negative counters, observaciones), plus the
permissions `crm.cargar_actividad` (VENTAS, ADMIN: load your own days) and `crm.ver_equipo` (ADMIN: every seller's
days). A new table only; no existing data changes.

Revision ID: 20270111_crm_actividad_diaria
Revises: 20270110_odoo_usuarios (piconf's Odoo P1, merges first)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270111_crm_actividad_diaria"
down_revision: Union[str, None] = "20270110_odoo_usuarios"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "crm_actividad_diaria"
CONTADORES = (
    "contactos_efectivos",
    "prospectos_nuevos",
    "cotizaciones",
    "seguimientos",
    "reuniones",
    "nuevos_clientes",
    "incidentes",
)
# (codigo, nombre, descripcion, categoria, orden, es_critico, roles)
PERMISOS = (
    (
        "crm.cargar_actividad",
        "Cargar mi actividad diaria",
        "Completar al cierre de cada jornada la actividad propia: contactos efectivos, prospectos nuevos, "
        "cotizaciones, seguimientos, reuniones, nuevos clientes, incidentes y observaciones.",
        "crm",
        10,
        False,
        ("VENTAS", "ADMIN"),
    ),
    (
        "crm.ver_equipo",
        "Ver la actividad diaria del equipo",
        "Ver la actividad diaria de todos los vendedores, con los días hábiles sin cargar.",
        "crm",
        20,
        False,
        ("ADMIN",),
    ),
)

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
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        # RESTRICT: a seller's history outlives them; users are deactivated, not deleted.
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("segmento", sa.String(10), nullable=False),
        *[sa.Column(c, sa.Integer(), nullable=False, server_default="0") for c in CONTADORES],
        sa.Column("observaciones", sa.Text(), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.UniqueConstraint("usuario_id", "fecha", name="uq_crm_actividad_diaria_usuario_fecha"),
        sa.CheckConstraint("segmento IN ('CF', 'CORPO')", name="ck_crm_actividad_diaria_segmento"),
        sa.CheckConstraint(
            " AND ".join(f"{c} >= 0" for c in CONTADORES), name="ck_crm_actividad_diaria_contadores_no_negativos"
        ),
    )
    # The names the model's index=True gives them.
    op.create_index("ix_crm_actividad_diaria_usuario_id", TABLE, ["usuario_id"])
    op.create_index("ix_crm_actividad_diaria_fecha", TABLE, ["fecha"])

    conn = op.get_bind()
    for codigo, nombre, descripcion, categoria, orden, es_critico, roles in PERMISOS:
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
        for rol in roles:
            conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": codigo})


def downgrade() -> None:
    conn = op.get_bind()
    for codigo, *_ in PERMISOS:
        conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
        conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
        conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    op.drop_table(TABLE)
