"""WhatsApp quick replies and the users' own variables, who each one is shared with, the values changed in a chat, each
user's own name, what the owner of a private variable answered about giving it with a shared reply, and the permission
to share.

New tables and one permission, granted to ADMIN (SUPERADMIN has every one); the owner gives it to others from the
screen. No existing data changes. Runs with `lock_timeout = '5s'` (as 20270187): the foreign keys lock `usuarios`,
`roles` and `whatsapp_chats` for a moment.

Revision ID: 20270227_whatsapp_quick_replies
Revises: 20270228_customer_phone_index
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270227_whatsapp_quick_replies"
down_revision: Union[str, None] = "20270228_customer_phone_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISSION = "whatsapp.share_quick_replies"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('quick_replies.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('quick_replies.lock_timeout_previous'), true)")


def _ref(name: str, table: str, ondelete: str, nullable: bool = True, kind=sa.Integer) -> sa.Column:
    return sa.Column(name, kind(), sa.ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable)


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _shared(table: str, assignments: str, parent: str, unique: str, *columns: sa.Column) -> None:
    """A text each user makes, and who it is shared with (`app.services.shared_texts`)."""
    op.create_table(
        table,
        sa.Column("id", sa.Integer(), primary_key=True),
        *columns,
        _ref("created_by", "usuarios", "SET NULL"),
        _now("created_at"),
        _ref("updated_by", "usuarios", "SET NULL"),
        _now("updated_at"),
        sa.UniqueConstraint("created_by", columns[1].name, name=unique),
    )
    op.create_table(
        assignments,
        sa.Column("id", sa.Integer(), primary_key=True),
        _ref(parent, table, "CASCADE", nullable=False),
        _ref("user_id", "usuarios", "CASCADE"),
        _ref("role_id", "roles", "CASCADE"),
        sa.CheckConstraint("(user_id IS NULL) <> (role_id IS NULL)", name=f"ck_{assignments}_one"),
    )
    for who in ("user", "role"):
        op.create_index(f"ix_{assignments}_{who}_id", assignments, [f"{who}_id"])
        op.create_index(
            f"uq_{assignments}_{who}",
            assignments,
            [parent, f"{who}_id"],
            unique=True,
            postgresql_where=sa.text(f"{who}_id IS NOT NULL"),
        )


def upgrade() -> None:
    _set_lock_timeout()
    _shared(
        "whatsapp_quick_replies",
        "whatsapp_quick_reply_assignments",
        "reply_id",
        "uq_whatsapp_quick_replies_shortcut",
        sa.Column("shortcut", sa.String(50), nullable=False),
        sa.Column("shortcut_key", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
    )
    _shared(
        "text_variables",
        "text_variable_assignments",
        "variable_id",
        "uq_text_variables_name",
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("name_key", sa.String(200), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "whatsapp_quick_reply_variables",
        sa.Column(
            "reply_id",
            sa.Integer(),
            sa.ForeignKey("whatsapp_quick_replies.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "variable_id", sa.Integer(), sa.ForeignKey("text_variables.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("shared", sa.Boolean(), nullable=False),
        _now("answered_at"),
    )
    op.create_index("ix_whatsapp_quick_reply_variables_variable_id", "whatsapp_quick_reply_variables", ["variable_id"])
    op.create_table(
        "text_variable_chat_values",
        sa.Column("id", sa.Integer(), primary_key=True),
        _ref("chat_id", "whatsapp_chats", "CASCADE", nullable=False, kind=sa.BigInteger),
        _ref("variable_id", "text_variables", "CASCADE"),
        sa.Column("value", sa.Text(), nullable=False),
        _ref("changed_by", "usuarios", "SET NULL"),
        _now("changed_at"),
    )
    op.create_index("ix_text_variable_chat_values_variable_id", "text_variable_chat_values", ["variable_id"])
    op.create_index(
        "uq_text_variable_chat_values_variable",
        "text_variable_chat_values",
        ["chat_id", "variable_id"],
        unique=True,
        postgresql_where=sa.text("variable_id IS NOT NULL"),
    )
    op.create_index(
        "uq_text_variable_chat_values_name",
        "text_variable_chat_values",
        ["chat_id"],
        unique=True,
        postgresql_where=sa.text("variable_id IS NULL"),
    )
    op.create_table(
        "text_user_names",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Compartir respuestas rápidas de WhatsApp',
                    'Compartir respuestas rápidas y variables con otros, por usuario o por rol, y editar las compartidas',
                    'whatsapp', 93, false, NOW())
            ON CONFLICT (codigo) DO NOTHING
            """
        ),
        {"codigo": "whatsapp.share_quick_replies"},
    )
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO roles_permisos_base (rol_id, permiso_id)
            SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
            WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
            ON CONFLICT DO NOTHING
            """
        ),
        {"codigo": PERMISSION},
    )
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    for table in ("usuarios_permisos_override", "roles_permisos_base"):
        op.get_bind().execute(
            sa.text(f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": PERMISSION},
        )
    op.get_bind().execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": PERMISSION})
    for table in (
        "text_user_names",
        "whatsapp_quick_reply_variables",
        "text_variable_chat_values",
        "text_variable_assignments",
        "text_variables",
        "whatsapp_quick_reply_assignments",
        "whatsapp_quick_replies",
    ):
        op.drop_table(table)
    _restore_lock_timeout()
