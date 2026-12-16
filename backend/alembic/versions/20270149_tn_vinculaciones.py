"""tn vinculaciones: per-variant TN links, per-field baseline, push log, and their permissions

Revision ID: 20270149_tn_vinculaciones
Revises: 20270147_gbp_ws_vendedores
Create Date: 2026-12-16

tn-vinculaciones S8. Three NEW, empty tables; no existing data changes:
- `tn_vinculos_variante`: one row per TN variant, imported hourly from GBP's `scriptTiendaNubeItems`; manual
  corrections are never overwritten by the import.
- `tn_sync_campos`: the per-field baseline (TN's value and ours when a link is set or a row joins the pilot).
- `tn_push_log`: every push to TN, shadow or real.

Two permissions, seeded for ADMIN (no role but ADMIN holds the TN permissions they mirror):
- `tn.vinculaciones.ver`: like `admin.ver_tn_reconciliacion`, which gates the TN reconcile tab.
- `tn.vinculaciones.corregir`: like `admin.gestionar_tn_publicacion`, the TN write gate.
SUPERADMIN passes every check implicitly. The downgrade drops the tables and the permissions with any later grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270149_tn_vinculaciones"
down_revision: Union[str, None] = "20270147_gbp_ws_vendedores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERMISOS = [
    {
        "codigo": "tn.vinculaciones.ver",
        "nombre": "Ver vinculaciones TN",
        "descripcion": "Ver los vínculos entre variantes de Tienda Nube e ítems (GBP, EAN, SKU, manual).",
        "categoria": "ventas_tn",
        "orden": 35,
        "es_critico": False,
    },
    {
        "codigo": "tn.vinculaciones.corregir",
        "nombre": "Corregir vinculaciones TN",
        "descripcion": "Confirmar, cambiar o no vincular el ítem de una variante de Tienda Nube.",
        "categoria": "ventas_tn",
        "orden": 36,
        "es_critico": False,
    },
]
ROLES = ("ADMIN",)

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, :es_critico, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")
_INSERT_ROL_PERMISO = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE r.codigo = :rol AND p.codigo = :codigo
    ON CONFLICT DO NOTHING
""")
_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def _crear_tablas() -> None:
    op.create_table(
        "tn_vinculos_variante",
        sa.Column("tn_variant_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("tn_product_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("origen", sa.String(16), nullable=False),
        sa.Column("estado", sa.String(16), nullable=False),
        sa.Column("motivo_estado", sa.String(40), nullable=True),
        sa.Column("gbp_item_id", sa.Integer(), nullable=True),
        sa.Column("gbp_relation_id", sa.BigInteger(), nullable=True),
        sa.Column("gbp_last_price", sa.Numeric(18, 2), nullable=True),
        sa.Column("gbp_last_promo", sa.Numeric(18, 2), nullable=True),
        sa.Column("gbp_last_stock", sa.Numeric(18, 4), nullable=True),
        sa.Column("gbp_last_update", sa.DateTime(), nullable=True),
        sa.Column("gbp_disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("gbp_leido_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("en_piloto", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_tn_vinculos_variante_tn_product_id", "tn_vinculos_variante", ["tn_product_id"])
    op.create_index("ix_tn_vinculos_variante_estado", "tn_vinculos_variante", ["estado"])

    op.create_table(
        "tn_sync_campos",
        sa.Column("tn_variant_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("campo", sa.String(32), primary_key=True),
        sa.Column("valor_tn", sa.Text(), nullable=True),
        sa.Column("valor_nuestro_base", sa.Text(), nullable=True),
        sa.Column("base_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("empujado_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("empujado_valor", sa.Text(), nullable=True),
    )

    op.create_table(
        "tn_push_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("tn_variant_id", sa.BigInteger(), nullable=False),
        sa.Column("campo", sa.String(32), nullable=False),
        sa.Column("valor_tn", sa.Text(), nullable=True),
        sa.Column("valor_nuevo", sa.Text(), nullable=True),
        sa.Column("modo", sa.String(8), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("detalle", sa.Text(), nullable=True),
        sa.Column("usuario_id", sa.Integer(), nullable=True),
        sa.Column("creado_el", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_tn_push_log_tn_variant_id", "tn_push_log", ["tn_variant_id"])
    op.create_index("ix_tn_push_log_creado_el", "tn_push_log", ["creado_el"])


def upgrade() -> None:
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("tn_vinculos_variante"):
        _crear_tablas()
    for permiso in PERMISOS:
        conn.execute(_INSERT_PERMISO, permiso)
        for rol in ROLES:
            conn.execute(_INSERT_ROL_PERMISO, {"rol": rol, "codigo": permiso["codigo"]})


def downgrade() -> None:
    op.drop_table("tn_push_log")
    op.drop_table("tn_sync_campos")
    op.drop_table("tn_vinculos_variante")
    conn = op.get_bind()
    for permiso in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": permiso["codigo"]})
