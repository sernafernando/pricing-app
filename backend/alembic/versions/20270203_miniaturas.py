"""miniaturas_fotos and miniaturas_logos: what the notebook images are drawn from

Revision ID: 20270203_miniaturas
Revises: 20270206_wa_contact_cards
Create Date: 2026-12-28

Two new tables, nothing else changes. The files live in `MINIATURAS_UPLOADS_DIR`; the downgrade leaves them there.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "20270203_miniaturas"
down_revision: Union[str, None] = "20270206_wa_contact_cards"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "miniaturas_fotos",
        sa.Column("item_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("archivo", sa.String(80), nullable=False),
        sa.Column("ancho", sa.Integer(), nullable=False),
        sa.Column("alto", sa.Integer(), nullable=False),
        sa.Column("esquinas", JSONB(), nullable=True),
        sa.Column("pantalla", sa.String(10), nullable=False, server_default="negra"),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("pantalla IN ('negra', 'windows')", name="ck_miniaturas_fotos_pantalla"),
    )
    op.create_table(
        "miniaturas_logos",
        sa.Column("clave", sa.String(120), primary_key=True),
        sa.Column("linea", sa.String(120), nullable=False),
        sa.Column("archivo", sa.String(80), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("miniaturas_logos")
    op.drop_table("miniaturas_fotos")
