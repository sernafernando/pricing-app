"""Mail templates: the texts, who they are shared with, and the permission to share them.

Two new tables and one permission, granted to ADMIN (SUPERADMIN has every one); the owner gives it to others from the
screen. No existing data changes. Runs with
`lock_timeout = '5s'` (as 20270184): the foreign keys lock `usuarios` and `roles` for a moment.

Revision ID: 20270187_mail_templates
Revises: 20270186_customer_email_index
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270187_mail_templates"
down_revision: Union[str, None] = "20270186_customer_email_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISSION = "mail.share_templates"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('mail_templates.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('mail_templates.lock_timeout_previous'), true)")


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)


def upgrade() -> None:
    _set_lock_timeout()
    op.create_table(
        "mail_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("subject", sa.String(500), nullable=False, server_default=""),
        sa.Column("body", sa.Text(), nullable=False),
        _user("created_by"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _user("updated_by"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_mail_templates_created_by", "mail_templates", ["created_by"])
    op.create_table(
        "mail_template_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("template_id", sa.Integer(), sa.ForeignKey("mail_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=True),
        sa.CheckConstraint("(user_id IS NULL) <> (role_id IS NULL)", name="ck_mail_template_assignments_one"),
    )
    for column in ("user_id", "role_id"):
        op.create_index(f"ix_mail_template_assignments_{column}", "mail_template_assignments", [column])
        op.create_index(
            f"uq_mail_template_assignments_{column.removesuffix('_id')}",
            "mail_template_assignments",
            ["template_id", column],
            unique=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Compartir plantillas de mail',
                    'Crear plantillas de mail para otros, por usuario o por rol, y editar las compartidas',
                    'mail', 4, false, NOW())
            ON CONFLICT (codigo) DO NOTHING
            """
        ),
        {"codigo": PERMISSION},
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
    op.drop_table("mail_template_assignments")
    op.drop_table("mail_templates")
    _restore_lock_timeout()
