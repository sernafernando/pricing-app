"""catalog competition: whether a side-panel list may decide C2 / Auto-aplicación

Revision ID: 20261130_catalog_competition_c2_eligible
Revises: 20261201_tn_orders_clientes
Create Date: 2026-11-30

A side-panel list (`source='side_panel'`) is read by a browser extension from ML's web page, so before it
decides real promo prices it is checked against ML's base winner (price_to_win). `c2_eligible` records the
outcome: True only for a list that passed that check; False when there was no base to check it against (it is
kept for display) or when a newer list of the catalog was rejected. NULL (every other row, any older row) is
never eligible: the flag is read only for side-panel rows. Additive: one nullable column, no default.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261130_catalog_competition_c2_eligible"
down_revision = "20261201_tn_orders_clientes"
branch_labels = None
depends_on = None

TABLE_NAME = "ml_catalog_competition"


def upgrade() -> None:
    op.add_column(TABLE_NAME, sa.Column("c2_eligible", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column(TABLE_NAME, "c2_eligible")
