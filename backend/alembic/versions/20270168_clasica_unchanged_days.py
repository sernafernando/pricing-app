"""Automatic Clásica deletion: delete the price when it has not varied in N days.

Revision ID: 20270168_clasica_unchanged_days
Revises: 20270167_ml_ads_ver_cupones
Create Date: 2026-12-22

Owner 22/12: "sumarle a ese menú que se borre el precio si este no varía en n días" (odd/tasks/
clasica-precio-mas-bajo.md, S3).
- `clasica_auto_delete_settings.unchanged_days` (NOT NULL, server default 90): the global N; 0 turns the condition off.
  The existing row reads 90. Owner 22/12: "que arranque prendida" and "arrancalo con 90 días, después lo ajusto a 30
  llegado el caso"; a price without a variation in its historial counts from when it was loaded.
- `clasica_auto_delete_overrides.unchanged_days` (nullable): per-product value, NULL = use the global one.
No other row changes. The downgrade drops both columns.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270168_clasica_unchanged_days"
down_revision: Union[str, None] = "20270167_ml_ads_ver_cupones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_UNCHANGED_DAYS = 90


def upgrade() -> None:
    op.add_column(
        "clasica_auto_delete_settings",
        sa.Column("unchanged_days", sa.Integer(), nullable=False, server_default=str(DEFAULT_UNCHANGED_DAYS)),
    )
    op.add_column("clasica_auto_delete_overrides", sa.Column("unchanged_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("clasica_auto_delete_overrides", "unchanged_days")
    op.drop_column("clasica_auto_delete_settings", "unchanged_days")
