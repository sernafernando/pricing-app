"""WhatsApp chats linked to customers and their states (WAHA stage 1 PR3; owner L13-L19, handoffs/waha-etapa1-diseno.md
sections c and "Chat states"): `whatsapp_chats` gets the customer it is linked to (`cust_id`, `link_source`,
`linked_by`, `linked_at`) and its state (`link_status`: pendiente, vinculado, prospecto, no_cliente; who, when and an
optional note). `interno` is not stored: it is derived from `whatsapp_numeros_internos`, the editable list of our own
staff and area numbers (seeded from a local file by `app.scripts.whatsapp_seed_internos`, never from here).
Permissions `whatsapp.vincular` and `whatsapp.config` go to ADMIN.

Revision ID: 20261213_whatsapp_vinculos
Revises: 20261212_anura_llamadas (#2457, Anura calls)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261213_whatsapp_vinculos"
down_revision: Union[str, None] = "20261212_anura_llamadas"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (codigo, nombre, descripcion, categoria, orden, es_critico)
PERMISOS = [
    (
        "whatsapp.vincular",
        "Vincular chats de WhatsApp a clientes",
        "Vincular o desvincular el número de un chat de WhatsApp con un cliente, y marcar chats como prospecto o "
        "descartado. Al vincular, el teléfono se guarda como contacto del cliente en Pricing (nunca en GBP). Cada "
        "cambio queda auditado.",
        "whatsapp",
        90,
        False,
    ),
    (
        "whatsapp.config",
        "Configurar números internos de WhatsApp",
        "Agregar, editar o quitar los números internos (personal y áreas de la empresa). Sus chats no se vinculan a "
        "clientes ni cuentan en las métricas de clientes. Cada cambio queda auditado.",
        "whatsapp",
        91,
        False,
    ),
]

ROL_PERMISOS = {"ADMIN": [p[0] for p in PERMISOS]}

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

_CHAT_COLUMNS = [
    "cust_id",
    "link_source",
    "linked_by",
    "linked_at",
    "link_status",
    "link_status_by",
    "link_status_at",
    "link_status_note",
]


def _usuario(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)


def upgrade() -> None:
    op.add_column("whatsapp_chats", sa.Column("cust_id", sa.Integer(), nullable=True))
    op.add_column("whatsapp_chats", sa.Column("link_source", sa.String(10), nullable=True))
    op.add_column("whatsapp_chats", _usuario("linked_by"))
    op.add_column("whatsapp_chats", sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("whatsapp_chats", sa.Column("link_status", sa.String(16), nullable=False, server_default="pendiente"))
    op.add_column("whatsapp_chats", _usuario("link_status_by"))
    op.add_column("whatsapp_chats", sa.Column("link_status_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("whatsapp_chats", sa.Column("link_status_note", sa.String(200), nullable=True))
    op.create_check_constraint(
        "ck_whatsapp_chats_link_status",
        "whatsapp_chats",
        "link_status IN ('pendiente', 'vinculado', 'prospecto', 'no_cliente')",
    )
    op.create_check_constraint(
        "ck_whatsapp_chats_link_source",
        "whatsapp_chats",
        "link_source IS NULL OR link_source IN ('phone', 'cuit', 'dni', 'manual')",
    )
    # Linked <=> it has a customer.
    op.create_check_constraint(
        "ck_whatsapp_chats_vinculado_cliente",
        "whatsapp_chats",
        "(link_status = 'vinculado') = (cust_id IS NOT NULL)",
    )
    op.create_index("ix_whatsapp_chats_cust_id", "whatsapp_chats", ["cust_id"])
    op.create_index("ix_whatsapp_chats_link_status", "whatsapp_chats", ["link_status"])

    op.create_table(
        "whatsapp_numeros_internos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False, unique=True),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _usuario("created_by"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    conn = op.get_bind()
    for codigo, nombre, descripcion, categoria, orden, es_critico in PERMISOS:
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
    for rol, codigos in ROL_PERMISOS.items():
        for codigo in codigos:
            conn.execute(_INSERT_ROL_PERMISO, {"rol_codigo": rol, "permiso_codigo": codigo})


def downgrade() -> None:
    conn = op.get_bind()
    for codigo, *_ in PERMISOS:
        conn.execute(_DELETE_ROLES_PERMISOS_BASE, {"codigo": codigo})
        conn.execute(_DELETE_USUARIOS_PERMISOS_OVERRIDE, {"codigo": codigo})
        conn.execute(_DELETE_PERMISO, {"codigo": codigo})
    op.drop_table("whatsapp_numeros_internos")
    op.drop_index("ix_whatsapp_chats_link_status", table_name="whatsapp_chats")
    op.drop_index("ix_whatsapp_chats_cust_id", table_name="whatsapp_chats")
    for name in (
        "ck_whatsapp_chats_vinculado_cliente",
        "ck_whatsapp_chats_link_source",
        "ck_whatsapp_chats_link_status",
    ):
        op.drop_constraint(name, "whatsapp_chats", type_="check")
    for column in reversed(_CHAT_COLUMNS):
        op.drop_column("whatsapp_chats", column)
