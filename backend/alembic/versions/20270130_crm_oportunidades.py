"""CRM D4b pipeline (D4 CRM PR 4, handoffs/crm-d4-plan.md §8): Daniela's CRM_PIPELINE sheet as three new tables.

- `crm_etapas`: the admin's stages (name, funnel order, default probability, result abierta/ganada/perdida, active),
  seeded with a suggestion the admin edits (Cotizado 25, Negociación 50, Ganado 100, Perdido 0).
- `crm_oportunidades`: each seller's opportunities.
- `crm_oportunidad_historial`: the values after each change of any edited field (owner: every change is history).

Permissions: `crm.oportunidades` (VENTAS, ADMIN: your own opportunities) and `crm.configurar_etapas` (ADMIN). Reading
every seller's reuses `crm.ver_equipo` (0111). New tables only; no existing data changes.

Revision ID: 20270130_crm_oportunidades
Revises: 20270129_preparacion_tamanos_bulto
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270130_crm_oportunidades"
down_revision: Union[str, None] = "20270129_preparacion_tamanos_bulto"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (nombre, orden, probabilidad, resultado): a suggestion; the owner's answer on the real stages is an admin edit.
ETAPAS = (
    ("Cotizado", 1, 25, "abierta"),
    ("Negociación", 2, 50, "abierta"),
    ("Ganado", 3, 100, "ganada"),
    ("Perdido", 4, 0, "perdida"),
)
# (codigo, nombre, descripcion, categoria, orden, es_critico, roles)
PERMISOS = (
    (
        "crm.oportunidades",
        "Cargar mis oportunidades",
        "Crear y seguir las oportunidades propias del pipeline: cliente o empresa, monto estimado, probabilidad, "
        "etapa y próxima acción. Con «Ver la actividad diaria del equipo» se ven y editan las de todos.",
        "crm",
        30,
        False,
        ("VENTAS", "ADMIN"),
    ),
    (
        "crm.configurar_etapas",
        "Configurar las etapas del pipeline",
        "Crear, renombrar, ordenar y desactivar las etapas del pipeline, con su probabilidad por defecto y si "
        "cuentan como abierta, ganada o perdida.",
        "crm",
        40,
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
    etapas = op.create_table(
        "crm_etapas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("nombre", sa.String(40), nullable=False),
        sa.Column("orden", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("probabilidad", sa.Integer(), nullable=False),
        sa.Column("resultado", sa.String(10), nullable=False),
        sa.Column("activa", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.CheckConstraint("probabilidad BETWEEN 0 AND 100", name="ck_crm_etapas_probabilidad"),
        sa.CheckConstraint("resultado IN ('abierta', 'ganada', 'perdida')", name="ck_crm_etapas_resultado"),
    )
    op.create_index("uq_crm_etapas_nombre", "crm_etapas", [sa.text("lower(nombre)")], unique=True)

    op.create_table(
        "crm_oportunidades",
        sa.Column("id", sa.Integer(), primary_key=True),
        # RESTRICT: a seller's pipeline outlives them; users are deactivated, not deleted.
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("cust_id", sa.Integer(), nullable=True),
        sa.Column("empresa", sa.String(120), nullable=True),
        sa.Column("segmento", sa.String(10), nullable=False),
        sa.Column("categoria", sa.String(60), nullable=True),
        sa.Column("monto_estimado", sa.Numeric(16, 2), nullable=False),
        sa.Column("probabilidad", sa.Integer(), nullable=False),
        sa.Column("etapa_id", sa.Integer(), sa.ForeignKey("crm_etapas.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("proxima_accion", sa.Text(), nullable=True),
        sa.Column("fecha_proxima_accion", sa.Date(), nullable=True),
        sa.Column("observaciones", sa.Text(), nullable=True),
        # The WhatsApp chat it was created from; SET NULL: the opportunity outlives a removed chat.
        sa.Column(
            "whatsapp_chat_id", sa.BigInteger(), sa.ForeignKey("whatsapp_chats.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("cust_id IS NOT NULL OR empresa IS NOT NULL", name="ck_crm_oportunidades_cliente"),
        sa.CheckConstraint("segmento IN ('CF', 'CORPO')", name="ck_crm_oportunidades_segmento"),
        sa.CheckConstraint("monto_estimado >= 0", name="ck_crm_oportunidades_monto"),
        sa.CheckConstraint("probabilidad BETWEEN 0 AND 100", name="ck_crm_oportunidades_probabilidad"),
    )
    # The names the model's index=True gives them.
    for columna in ("usuario_id", "cust_id", "etapa_id", "whatsapp_chat_id"):
        op.create_index(f"ix_crm_oportunidades_{columna}", "crm_oportunidades", [columna])

    op.create_table(
        "crm_oportunidad_historial",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "oportunidad_id", sa.Integer(), sa.ForeignKey("crm_oportunidades.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("etapa_id", sa.Integer(), sa.ForeignKey("crm_etapas.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("probabilidad", sa.Integer(), nullable=False),
        sa.Column("monto_estimado", sa.Numeric(16, 2), nullable=False),
        sa.Column("proxima_accion", sa.Text(), nullable=True),
        sa.Column("fecha_proxima_accion", sa.Date(), nullable=True),
        # The seller and customer after the change, so a reassignment shows.
        sa.Column("vendedor_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cust_id", sa.Integer(), nullable=True),
        sa.Column("empresa", sa.String(120), nullable=True),
        sa.Column("segmento", sa.String(10), nullable=True),
        sa.Column("categoria", sa.String(60), nullable=True),
        sa.Column("observaciones", sa.Text(), nullable=True),
        # Who made the change.
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_crm_oportunidad_historial_oportunidad_id", "crm_oportunidad_historial", ["oportunidad_id"])

    op.bulk_insert(
        etapas,
        [dict(nombre=n, orden=o, probabilidad=p, resultado=r, activa=True) for n, o, p, r in ETAPAS],
    )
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
    op.drop_table("crm_oportunidad_historial")
    op.drop_table("crm_oportunidades")
    op.drop_table("crm_etapas")
