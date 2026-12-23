"""mail_dominios: each domain's IMAP and SMTP servers, filled from the mailboxes already loaded.

One row per domain that has mailboxes, with the servers most of them use (ties: the lowest mailbox id) and
"address = user" on only when every mailbox of the domain logs in with its own address. `mail_buzones` is not
touched: a mailbox keeps its own servers.

Revision ID: 20270157_mail_dominios
Revises: 20270156_mail_firmas
"""

import sqlalchemy as sa
from alembic import op

revision = "20270157_mail_dominios"
down_revision = "20270156_mail_firmas"
branch_labels = None
depends_on = None

_LLENAR = """
INSERT INTO mail_dominios (dominio, imap_host, imap_puerto, smtp_host, smtp_puerto, usuario_es_direccion)
SELECT s.dominio, s.imap_host, s.imap_puerto, s.smtp_host, s.smtp_puerto, f.todos
FROM (
    SELECT DISTINCT ON (dominio) dominio, imap_host, imap_puerto, smtp_host, smtp_puerto
    FROM (
        SELECT lower(split_part(direccion, '@', 2)) AS dominio, imap_host, imap_puerto, smtp_host, smtp_puerto,
               count(*) OVER (PARTITION BY lower(split_part(direccion, '@', 2)), imap_host, imap_puerto,
                                           smtp_host, smtp_puerto) AS usos,
               id
        FROM mail_buzones
        WHERE split_part(direccion, '@', 2) <> ''
    ) b
    ORDER BY dominio, usos DESC, id
) s
JOIN (
    SELECT lower(split_part(direccion, '@', 2)) AS dominio, bool_and(lower(usuario) = lower(direccion)) AS todos
    FROM mail_buzones
    GROUP BY 1
) f ON f.dominio = s.dominio
"""


def upgrade() -> None:
    op.create_table(
        "mail_dominios",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dominio", sa.String(255), nullable=False),
        sa.Column("imap_host", sa.String(255), nullable=False),
        sa.Column("imap_puerto", sa.Integer(), nullable=False),
        sa.Column("smtp_host", sa.String(255), nullable=False),
        sa.Column("smtp_puerto", sa.Integer(), nullable=False),
        sa.Column("usuario_es_direccion", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("actualizado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("dominio", name="uq_mail_dominios_dominio"),
    )
    op.execute(_LLENAR)


def downgrade() -> None:
    op.drop_table("mail_dominios")
