"""Company mail E1: the mailboxes, who sees each one, and the three mail permissions.

Revision ID: 20270134_mail_buzones
Revises: 20270137_odoo_proyectos_permiso
Create Date: 2026-12-14

handoffs/mail-imap-plan.md §3-§5. Same release batch as 0133 (Anura) and 0137 (Odoo proyectos), ordered after them.

- `mail_buzones`: one Ferozo mailbox (IMAP and SMTP host/port, user). The password is a Fernet token
  (`MAIL_CREDENTIALS_KEYS`), never plaintext.
- `mail_buzon_asignaciones`: the users and roles that see a mailbox (exactly one of the two per row).
- Permissions, with no grant to any role: SUPERADMIN (the owner) holds them implicitly; the owner assigns `mail.ver`
  and `mail.escribir` from Roles/Usuarios. `mail.administrar` loads the mailboxes and their passwords.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270134_mail_buzones"
down_revision: Union[str, None] = "20270137_odoo_proyectos_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISOS = [
    {
        "codigo": "mail.administrar",
        "nombre": "Administrar buzones de mail",
        "descripcion": "Cargar los buzones de la empresa, sus contraseñas y a quién se asigna cada uno",
        "orden": 1,
        "es_critico": True,
    },
    {
        "codigo": "mail.ver",
        "nombre": "Ver mail",
        "descripcion": "Leer los buzones asignados, en la bandeja, las fichas y la MCP",
        "orden": 2,
        "es_critico": False,
    },
    {
        "codigo": "mail.escribir",
        "nombre": "Enviar mail",
        "descripcion": "Responder y enviar desde los buzones asignados, también desde la MCP",
        "orden": 3,
        "es_critico": True,
    },
]


def upgrade() -> None:
    op.create_table(
        "mail_buzones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("direccion", sa.String(255), nullable=False, unique=True),
        sa.Column("nombre", sa.String(100), nullable=False),
        sa.Column("imap_host", sa.String(255), nullable=False),
        sa.Column("imap_puerto", sa.Integer(), nullable=False),
        sa.Column("smtp_host", sa.String(255), nullable=False),
        sa.Column("smtp_puerto", sa.Integer(), nullable=False),
        sa.Column("usuario", sa.String(255), nullable=False),
        sa.Column("password_cifrada", sa.LargeBinary(), nullable=False),
        sa.Column("carpeta_enviados", sa.String(255), nullable=True),
        sa.Column("activo", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("ultimo_error", sa.String(500), nullable=True),
        sa.Column("creado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "mail_buzon_asignaciones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "buzon_id", sa.Integer(), sa.ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False, index=True
        ),
        sa.Column(
            "usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True, index=True
        ),
        sa.Column("rol_id", sa.Integer(), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=True, index=True),
        sa.CheckConstraint("(usuario_id IS NULL) <> (rol_id IS NULL)", name="ck_mail_buzon_asignaciones_uno"),
    )
    op.create_index(
        "uq_mail_buzon_asignaciones_usuario",
        "mail_buzon_asignaciones",
        ["buzon_id", "usuario_id"],
        unique=True,
        postgresql_where=sa.text("usuario_id IS NOT NULL"),
    )
    op.create_index(
        "uq_mail_buzon_asignaciones_rol",
        "mail_buzon_asignaciones",
        ["buzon_id", "rol_id"],
        unique=True,
        postgresql_where=sa.text("rol_id IS NOT NULL"),
    )
    conn = op.get_bind()
    for permiso in PERMISOS:
        conn.execute(
            sa.text(
                """
                INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
                VALUES (:codigo, :nombre, :descripcion, 'mail', :orden, :es_critico, NOW())
                ON CONFLICT (codigo) DO NOTHING
                """
            ),
            permiso,
        )


def downgrade() -> None:
    conn = op.get_bind()
    codigos = tuple(p["codigo"] for p in PERMISOS)
    conn.execute(
        sa.text(
            "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo IN :c)"
        ).bindparams(sa.bindparam("c", expanding=True)),
        {"c": codigos},
    )
    conn.execute(
        sa.text(
            "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo IN :c)"
        ).bindparams(sa.bindparam("c", expanding=True)),
        {"c": codigos},
    )
    conn.execute(
        sa.text("DELETE FROM permisos WHERE codigo IN :c").bindparams(sa.bindparam("c", expanding=True)),
        {"c": codigos},
    )
    op.drop_table("mail_buzon_asignaciones")
    op.drop_table("mail_buzones")
