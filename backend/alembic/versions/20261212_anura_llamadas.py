"""Anura call history kept in Pricing (anura-etapa1 S1): `anura_llamadas` (one row per Anura call, unique by Anura's
id), `anura_sync_estado` (where the `anura.llamadas` worker handler is) and `anura_credencial` (the refresh token Anura
rotated to, S5). New tables only: nothing existing changes.

Merge order: #2458 (ventas_fuera_editar_costo_permiso) -> this one.

Revision ID: 20261212_anura_llamadas
Revises: 20261221_ventas_fuera_editar_costo_permiso (#2458)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261212_anura_llamadas"
down_revision: Union[str, None] = "20261221_ventas_fuera_editar_costo_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "anura_llamadas",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("anura_id", sa.BigInteger(), nullable=False),
        sa.Column("fecha", sa.DateTime(timezone=True), nullable=False),
        sa.Column("direccion", sa.String(16), nullable=False),
        sa.Column("numero_externo", sa.String(20), nullable=True),
        sa.Column("estado", sa.String(40), nullable=True),
        sa.Column("ultima_accion", sa.String(40), nullable=True),
        sa.Column("duracion_seg", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("segundos_facturados", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cuenta_id", sa.BigInteger(), nullable=True),
        sa.Column("cuenta_nombre", sa.String(120), nullable=True),
        sa.Column("grabada", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("leida_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("anura_id", name="uq_anura_llamadas_anura_id"),
    )
    op.create_index("ix_anura_llamadas_fecha", "anura_llamadas", ["fecha"])
    op.create_index("ix_anura_llamadas_numero_externo", "anura_llamadas", ["numero_externo"])
    op.create_table(
        "anura_sync_estado",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reconciliado_hasta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backfill_hasta", sa.Date(), nullable=True),
        sa.Column("backfill_vacios", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("backfill_completo_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_anura_sync_estado_unica"),
    )
    op.create_table(
        "anura_credencial",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column("origen_env", sa.String(64), nullable=False),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("id = 1", name="ck_anura_credencial_unica"),
    )


def downgrade() -> None:
    op.drop_table("anura_credencial")
    op.drop_table("anura_sync_estado")
    op.drop_index("ix_anura_llamadas_numero_externo", table_name="anura_llamadas")
    op.drop_index("ix_anura_llamadas_fecha", table_name="anura_llamadas")
    op.drop_table("anura_llamadas")
