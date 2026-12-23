"""Own tax registry, part 1 (ARCA): `partner_tax_status`, `partner_tax_review`, `partner_tax_config`,
`afip_access_tickets`.

Revision ID: 20270178_partner_tax_status
Revises: 20270181_anura_registro_llamadas
Create Date: 2026-12-23

Owner 23/12: "hay que hacer el padrón propio". Four new tables, nothing existing is rewritten or locked:
- `partner_tax_status`: ARCA's last answer per CUIT;
- `partner_tax_review`: partners whose stored IVA condition differs from ARCA's;
- `partner_tax_config`: one row (id 1), the nightly job's switch OFF, 30-day TTL, 90-day active window;
- `afip_access_tickets`: ARCA's access tickets, encrypted, shared by the processes that ask ARCA.
Permission `administracion.gestionar_padron` (switch, periods, mark reviewed), granted to ADMIN only; SUPERADMIN has
it implicitly. The downgrade drops the tables and the permission with its grants.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270178_partner_tax_status"
down_revision: Union[str, None] = "20270181_anura_registro_llamadas"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISO = {
    "codigo": "administracion.gestionar_padron",
    "nombre": "Gestionar el padrón de ARCA",
    "descripcion": "Prender o apagar la consulta nocturna a ARCA, cambiar sus plazos y marcar diferencias como revisadas",
    "categoria": "administracion",
    "orden": 90,
    "es_critico": False,
}

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")
_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = 'ADMIN' AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")
_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    op.create_table(
        "partner_tax_status",
        sa.Column("cuit", sa.String(11), primary_key=True),
        sa.Column("vat_condition", sa.String(64), nullable=True),
        sa.Column("vat_reason", sa.String(300), nullable=True),
        sa.Column("income_tax", sa.Boolean(), nullable=True),
        sa.Column("monotributo_category", sa.String(64), nullable=True),
        sa.Column("key_status", sa.String(32), nullable=True),
        sa.Column("source", sa.String(20), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(40), nullable=True),
        sa.Column("active_on", sa.Date(), nullable=True),
    )
    op.create_index("ix_partner_tax_status_active_on", "partner_tax_status", ["active_on", "checked_at"])
    op.create_table(
        "partner_tax_review",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("partner_type", sa.String(10), nullable=False),
        sa.Column("partner_id", sa.Integer(), nullable=False),
        sa.Column("cuit", sa.String(11), nullable=False),
        sa.Column("stored_condition", sa.String(255), nullable=False),
        sa.Column("arca_condition", sa.String(64), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("status", sa.String(10), nullable=False, server_default="open"),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.UniqueConstraint("partner_type", "partner_id", name="uq_partner_tax_review_partner"),
        sa.CheckConstraint("partner_type IN ('customer', 'supplier')", name="ck_partner_tax_review_type"),
        sa.CheckConstraint("status IN ('open', 'reviewed')", name="ck_partner_tax_review_status"),
    )
    op.create_index("ix_partner_tax_review_status", "partner_tax_review", ["status", "detected_at"])
    op.create_index("ix_partner_tax_review_cuit", "partner_tax_review", ["cuit"])
    op.create_table(
        "partner_tax_config",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("ttl_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("active_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.execute("INSERT INTO partner_tax_config (id) VALUES (1)")
    op.create_table(
        "afip_access_tickets",
        sa.Column("environment", sa.String(20), primary_key=True),
        sa.Column("wsid", sa.String(64), primary_key=True),
        sa.Column("cert_sha256", sa.String(64), primary_key=True),
        sa.Column("ticket_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, PERMISO)
    conn.execute(_INSERT_ROL_PERMISO, {"codigo": PERMISO["codigo"]})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": PERMISO["codigo"]})
    op.drop_table("afip_access_tickets")
    op.drop_table("partner_tax_config")
    op.drop_index("ix_partner_tax_review_cuit", table_name="partner_tax_review")
    op.drop_index("ix_partner_tax_review_status", table_name="partner_tax_review")
    op.drop_table("partner_tax_review")
    op.drop_index("ix_partner_tax_status_active_on", table_name="partner_tax_status")
    op.drop_table("partner_tax_status")
