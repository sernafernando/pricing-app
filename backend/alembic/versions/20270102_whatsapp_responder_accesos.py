"""WhatsApp inbox permissions per line: whatsapp.responder, whatsapp.ver_todas_lineas and read-only customer grants

Revision ID: 20270102_whatsapp_responder_accesos
Revises: 20270101_whatsapp_ver_permiso
Create Date: 2026-12-03

WAHA bandeja B1b (handoffs/waha-bandeja-plan.md section C):
- Owner L-owner-0312-2: everyone reads and writes the shared line; each seller reads only his own line, unless a
  customer's history is granted to someone else, read-only.
- Owner L-owner-0312-3: sellers reply from Pricing.
- Owner L-owner-0312-4: one manager reads every line.

Changes:
- `whatsapp.responder`: send from the inbox (B6), on the shared line or one's own line. ADMIN only.
- `whatsapp.ver_todas_lineas`: read every seller's own line too (read-only: never send on another seller's line).
  ADMIN by role. User `dmendoza` gets it plus `whatsapp.ver` as user overrides (her GERENTE role keeps neither).
- Table `whatsapp_accesos_cliente`: read-only grants of one customer's chats on one line, with an optional end date.
- `whatsapp.ver`'s description no longer says Pricing never sends (it does, with `whatsapp.responder`).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270102_whatsapp_responder_accesos"
down_revision: Union[str, None] = "20270101_whatsapp_ver_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISOS = [
    {
        "codigo": "whatsapp.responder",
        "nombre": "Responder chats de WhatsApp",
        "descripcion": (
            "Enviar mensajes desde la bandeja de WhatsApp de Pricing: en la línea compartida y en la línea propia. "
            "Nunca en la línea de otro vendedor. Cada envío queda auditado."
        ),
        "orden": 90,
    },
    {
        "codigo": "whatsapp.ver_todas_lineas",
        "nombre": "Ver los chats de todas las líneas de WhatsApp",
        "descripcion": (
            "Leer también los chats de las líneas propias de cada vendedor, no solo la compartida y la suya. "
            "Solo lectura: no permite responder en la línea de otro."
        ),
        "orden": 91,
    },
]

# Owner L-owner-0312-4: per user, not the user's GERENTE role.
USUARIO = "dmendoza"
PERMISOS_USUARIO = ("whatsapp.ver", "whatsapp.ver_todas_lineas")
_MOTIVO = f"Migración {revision}: leer todas las líneas de WhatsApp (decisión del dueño)"

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, 'whatsapp', :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

_INSERT_USUARIO_PERMISO = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT u.id, p.id, true, :motivo, NOW() FROM usuarios u CROSS JOIN permisos p
    WHERE u.username = :username AND p.codigo = :codigo
    ON CONFLICT (usuario_id, permiso_id) DO NOTHING
""")

# Only the override this migration added: whatsapp.ver itself belongs to 20270101.
_DELETE_USUARIO_PERMISO = sa.text("""
    DELETE FROM usuarios_permisos_override
    WHERE motivo = :motivo AND permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)
""")

# whatsapp.ver is 20270101's; only its text changes here, and goes back on downgrade.
_DESCRIPCION_VER = sa.text("UPDATE permisos SET descripcion = :descripcion WHERE codigo = 'whatsapp.ver'")
VER_ANTES = (
    "Ver la bandeja de WhatsApp de Pricing: los chats de los teléfonos conectados, sus mensajes, el cliente "
    "vinculado y su vendedor. Solo lectura: desde Pricing no se envían mensajes."
)
VER_AHORA = (
    "Ver la bandeja de WhatsApp de Pricing: los chats de la línea compartida y de la línea propia (o de todas, con "
    "whatsapp.ver_todas_lineas), sus mensajes, el cliente vinculado y su vendedor. Para responder hace falta "
    "whatsapp.responder."
)

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def _usuario(name: str, ondelete: str = "SET NULL", nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "whatsapp_accesos_cliente",
        sa.Column("id", sa.Integer(), primary_key=True),
        _usuario("usuario_id", ondelete="CASCADE", nullable=False),
        sa.Column("cust_id", sa.Integer(), nullable=False),
        sa.Column("phone_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id", ondelete="CASCADE"), nullable=False),
        sa.Column("motivo", sa.String(200), nullable=True),
        _usuario("otorgado_por"),
        sa.Column("desde", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("hasta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocado_at", sa.DateTime(timezone=True), nullable=True),
        _usuario("revocado_por"),
    )
    op.create_index(
        "uq_whatsapp_accesos_cliente_vigente",
        "whatsapp_accesos_cliente",
        ["usuario_id", "cust_id", "phone_id"],
        unique=True,
        postgresql_where=sa.text("revocado_at IS NULL"),
    )
    op.create_index("ix_whatsapp_accesos_cliente_cust_phone", "whatsapp_accesos_cliente", ["cust_id", "phone_id"])

    conn = op.get_bind()
    for permiso in PERMISOS:
        conn.execute(_INSERT_PERMISO, permiso)
        conn.execute(_INSERT_ROL_PERMISO, {"codigo": permiso["codigo"]})
    conn.execute(_DESCRIPCION_VER, {"descripcion": VER_AHORA})
    for codigo in PERMISOS_USUARIO:
        conn.execute(_INSERT_USUARIO_PERMISO, {"username": USUARIO, "codigo": codigo, "motivo": _MOTIVO})


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(_DELETE_USUARIO_PERMISO, {"codigo": "whatsapp.ver", "motivo": _MOTIVO})
    conn.execute(_DESCRIPCION_VER, {"descripcion": VER_ANTES})
    for permiso in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": permiso["codigo"]})
    op.drop_table("whatsapp_accesos_cliente")
