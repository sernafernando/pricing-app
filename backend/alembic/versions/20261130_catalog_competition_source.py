"""catalog competition: where each snapshot came from + price_to_win base data

Revision ID: 20261130_catalog_competition_source
Revises: 20261126_combo_componentes_cantidad_negativa
Create Date: 2026-11-30

Since 2026-11-23 MercadoLibre blocks `/products/{cpid}/items` (403 PolicyAgent). While it does,
the snapshot is built from the endpoints that still answer (price_to_win v2 + the buy-box
winner of `/products/{cpid}`). `side_panel` is reserved for the full list read from ML's
catalog page (a later change stores it). `source` tells them apart; every existing row is a
full list (`items_api`). Additive only: nullable columns and a defaulted one.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261130_catalog_competition_source"
down_revision = "20261126_combo_componentes_cantidad_negativa"
branch_labels = None
depends_on = None

TABLE_NAME = "ml_catalog_competition"


def upgrade() -> None:
    op.add_column(
        TABLE_NAME,
        sa.Column("source", sa.String(length=20), nullable=False, server_default="items_api"),
    )
    op.add_column(TABLE_NAME, sa.Column("ptw_status", sa.String(length=30), nullable=True))
    op.add_column(TABLE_NAME, sa.Column("price_to_win", sa.Numeric(18, 2), nullable=True))
    op.add_column(TABLE_NAME, sa.Column("price_to_win_ars", sa.Numeric(18, 2), nullable=True))


def downgrade() -> None:
    op.drop_column(TABLE_NAME, "price_to_win_ars")
    op.drop_column(TABLE_NAME, "price_to_win")
    op.drop_column(TABLE_NAME, "ptw_status")
    op.drop_column(TABLE_NAME, "source")
