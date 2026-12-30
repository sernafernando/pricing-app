"""Lending WhatsApp chats: a whole line, answering, and answering by another line.

Owner (2026-12-30): whoever covers a seller reads and answers, or answers by another line; either one customer or the
whole line is lent; a person who is not a line's owner may lend anybody's.

- `whatsapp_accesos_cliente`: `cust_id` empty = the whole line; `puede_responder` (false on the rows already there:
  they stay read-only); `responder_phone_id` = the line the answers leave by (empty = the lent one).
- `whatsapp_envios.via_phone_id`: the line a send left by when it was not the chat's own.
- `crm_clasificaciones`: one class per chat, day and seller (before: per chat and day): a chat lent in the middle of a
  day has a conversation of the seller and one of whoever covers.
- Permission `whatsapp.prestar`, for administrators only. Another person gets it by hand, after the deploy.

The downgrade deletes the loans of a whole line (their table required a customer before); the other loans go back to
read-only, and a lent chat no longer shows what left by another line (each message stays in its own line's chat).

Revision ID: 20270230_whatsapp_lend_chats
Revises: 20270227_whatsapp_quick_replies
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270230_whatsapp_lend_chats"
down_revision: Union[str, None] = "20270227_whatsapp_quick_replies"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOANS = "whatsapp_accesos_cliente"
SENDS = "whatsapp_envios"
WHOLE_LINE = "uq_whatsapp_accesos_linea_vigente"
VIA = "ix_whatsapp_envios_via"
CLASS_INDEX = "uq_crm_clasificaciones_chat_fecha_clase"

PERMISSION = {
    "codigo": "whatsapp.prestar",
    "nombre": "Prestar chats y líneas de WhatsApp",
    "descripcion": (
        "Prestar a un compañero los chats de un cliente o la línea entera de cualquier vendedor, y quitar esos "
        "préstamos (por ejemplo, por vacaciones). No permite prestarse a uno mismo, escribir en líneas ajenas ni "
        "configurar WhatsApp."
    ),
    "orden": 93,
}

_INSERT_PERMISSION = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, 'whatsapp', :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_INSERT_ROLE_PERMISSION = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")

# whatsapp.responder is 20270102's; only its text changes here, and goes back on downgrade.
_DESCRIBE = sa.text("UPDATE permisos SET descripcion = :descripcion WHERE codigo = 'whatsapp.responder'")
ANSWER_BEFORE = (
    "Enviar mensajes desde la bandeja de WhatsApp de Pricing: en la línea compartida y en la línea propia. "
    "Nunca en la línea de otro vendedor. Cada envío queda auditado."
)
ANSWER_NOW = (
    "Enviar mensajes desde la bandeja de WhatsApp de Pricing: en la línea compartida, en la línea propia y en los "
    "chats que un compañero le prestó. Cada envío queda auditado."
)

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def _class_index(columns: list[str]) -> None:
    op.drop_index(CLASS_INDEX, table_name="crm_clasificaciones")
    op.create_index(
        CLASS_INDEX,
        "crm_clasificaciones",
        columns,
        unique=True,
        postgresql_where=sa.text("tipo NOT IN ('no_correspondia', 'contactado_mail')"),
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '60s'")
    op.alter_column(LOANS, "cust_id", existing_type=sa.Integer(), nullable=True)
    op.add_column(LOANS, sa.Column("puede_responder", sa.Boolean(), nullable=False, server_default=sa.false()))
    # No ON DELETE: a loan whose line vanished would otherwise answer by the lent one without anybody choosing it.
    op.add_column(
        LOANS, sa.Column("responder_phone_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id"), nullable=True)
    )
    op.create_index(
        WHOLE_LINE,
        LOANS,
        ["usuario_id", "phone_id"],
        unique=True,
        postgresql_where=sa.text("cust_id IS NULL AND revocado_at IS NULL"),
    )
    op.add_column(SENDS, sa.Column("via_phone_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id"), nullable=True))
    op.create_index(VIA, SENDS, ["chat_id"], postgresql_where=sa.text("via_phone_id IS NOT NULL"))

    _class_index(["whatsapp_chat_id", "fecha", "usuario_id"])

    conn = op.get_bind()
    conn.execute(_INSERT_PERMISSION, PERMISSION)
    conn.execute(_INSERT_ROLE_PERMISSION, {"codigo": PERMISSION["codigo"]})
    conn.execute(_DESCRIBE, {"descripcion": ANSWER_NOW})


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '60s'")
    conn = op.get_bind()
    # The newest class of a chat's day stays, as when there was room for one.
    conn.execute(
        sa.text("""
            DELETE FROM crm_clasificaciones vieja USING crm_clasificaciones nueva
            WHERE vieja.whatsapp_chat_id = nueva.whatsapp_chat_id AND vieja.fecha = nueva.fecha
              AND vieja.tipo NOT IN ('no_correspondia', 'contactado_mail')
              AND nueva.tipo NOT IN ('no_correspondia', 'contactado_mail')
              AND (vieja.clasificado_at, vieja.id) < (nueva.clasificado_at, nueva.id)
        """)
    )
    _class_index(["whatsapp_chat_id", "fecha"])
    conn.execute(_DESCRIBE, {"descripcion": ANSWER_BEFORE})
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISSION["codigo"]})
    op.drop_index(VIA, table_name=SENDS)
    op.drop_column(SENDS, "via_phone_id")
    op.drop_index(WHOLE_LINE, table_name=LOANS)
    op.drop_column(LOANS, "responder_phone_id")
    op.drop_column(LOANS, "puede_responder")
    op.execute(f"DELETE FROM {LOANS} WHERE cust_id IS NULL")
    op.alter_column(LOANS, "cust_id", existing_type=sa.Integer(), nullable=False)
