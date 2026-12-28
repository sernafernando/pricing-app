"""Mercado Pago transfers: the reports asked for, the transfers read from them, and who may see them

Revision ID: 20270201_mp_transferencias
Revises: 20270199_etiqueta_copias
Create Date: 2026-12-28

Two new, empty tables and the permission `mercadopago.ver_transferencias`, for SUPERADMIN and ADMIN (owner, 28/12).
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270201_mp_transferencias"
down_revision: Union[str, None] = "20270199_etiqueta_copias"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODIGO = "mercadopago.ver_transferencias"
EN_CURSO = sa.text("estado IN ('pendiente', 'generando')")


def upgrade() -> None:
    op.create_table(
        "mp_informes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("desde", sa.Date(), nullable=False),
        sa.Column("hasta", sa.Date(), nullable=False),
        sa.Column("corte_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.Column("error", sa.String(300), nullable=True),
        sa.Column("columnas", sa.JSON(), nullable=True),
        sa.Column("archivo", sa.String(255), nullable=True),
        sa.Column("pedido_por_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("pedido_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("generado_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("terminado_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_mp_informes_en_curso", "mp_informes", ["desde", "hasta"], unique=True, postgresql_where=EN_CURSO
    )
    op.create_index("ix_mp_informes_desde_hasta", "mp_informes", ["desde", "hasta"])
    op.create_index("ix_mp_informes_pedido_at", "mp_informes", ["pedido_at"])
    op.create_index("ix_mp_informes_pedido_por_id", "mp_informes", ["pedido_por_id"])
    op.create_table(
        "mp_transferencias",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("informe_id", sa.Integer(), sa.ForeignKey("mp_informes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sentido", sa.String(8), nullable=False),
        sa.Column("mp_id", sa.String(100), nullable=False),
        sa.Column("fecha_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("importe", sa.Numeric(17, 2), nullable=False),
        sa.Column("devuelta", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("moneda", sa.String(10), nullable=True),
        sa.Column("referencia", sa.String(255), nullable=True),
        sa.Column("destino", sa.String(200), nullable=True),
        sa.Column("contraparte", sa.String(255), nullable=True),
        sa.Column("otros", sa.JSON(), nullable=True),
    )
    op.create_index("ix_mp_transferencias_informe_id", "mp_transferencias", ["informe_id"])
    op.create_index("ix_mp_transferencias_sentido_mp_id", "mp_transferencias", ["sentido", "mp_id"])
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
            VALUES (:codigo, 'Ver transferencias de Mercado Pago',
                    'Consultar las transferencias recibidas y enviadas, con nombres y cuentas de terceros',
                    'mercadopago', 1, true, NOW())
            ON CONFLICT (codigo) DO NOTHING
            """
        ),
        {"codigo": CODIGO},
    )
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO roles_permisos_base (rol_id, permiso_id)
            SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
            WHERE r.codigo IN ('SUPERADMIN', 'ADMIN') AND p.codigo = :codigo
            ON CONFLICT DO NOTHING
            """
        ),
        {"codigo": CODIGO},
    )


def downgrade() -> None:
    for table in ("usuarios_permisos_override", "roles_permisos_base"):
        op.get_bind().execute(
            sa.text(f"DELETE FROM {table} WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)"),
            {"codigo": CODIGO},
        )
    op.get_bind().execute(sa.text("DELETE FROM permisos WHERE codigo = :codigo"), {"codigo": CODIGO})
    op.drop_table("mp_transferencias")
    op.drop_table("mp_informes")
