"""Anura's access renews itself: `anura_renovacion` (one row: the limits and the result of the offline token requests,
which Anura penalizes when repeated) and `anura_credencial.sesion_desde` (when the session in use started, to renew it
before Anura ends it).

A new table and a new nullable column: the stored credential is not touched.

Revision ID: 20270182_anura_renovacion
Revises: 20270177_ml_coupon_seed_used
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270182_anura_renovacion"
down_revision: Union[str, None] = "20270177_ml_coupon_seed_used"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("anura_credencial", sa.Column("sesion_desde", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "anura_renovacion",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("origen_env", sa.String(64), nullable=False),
        sa.Column("intento_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fallos_seguidos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_codigo", sa.String(80), nullable=True),
        sa.Column("candidato", sa.Text(), nullable=True),
        sa.Column("candidato_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("renovado_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("alerta", sa.String(20), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_anura_renovacion_unica"),
    )


def downgrade() -> None:
    op.drop_table("anura_renovacion")
    op.drop_column("anura_credencial", "sesion_desde")
