"""Automatic Clásica deletion: delete the price when it has not varied in N days.

Revision ID: 20270168_clasica_unchanged_days
Revises: 20270165_tn_orders_mirror_bigint
Create Date: 2026-12-22

Owner 22/12: "sumarle a ese menú que se borre el precio si este no varía en n días" (odd/tasks/
clasica-precio-mas-bajo.md, S3).
- `clasica_auto_delete_settings.unchanged_days` (NOT NULL, server default 30): the global N; 0 turns the condition off.
  The existing row reads 30: proposed default, NOT confirmed yet. The PR is on hold until the owner confirms it with
  the count of prices the first run would delete (handoffs/clasica-precio-mas-bajo-queries.md, QC), and the
  interaction with the lowest-publication rule: a price that correctly follows a stable publication leaves no
  historial row, so after N days it is deleted too (and stays deleted until that publication changes).
- `clasica_auto_delete_overrides.unchanged_days` (nullable): per-product value, NULL = use the global one.
No other row changes. The downgrade drops both columns.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270168_clasica_unchanged_days"
down_revision: Union[str, None] = "20270165_tn_orders_mirror_bigint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_UNCHANGED_DAYS = 30


def upgrade() -> None:
    op.add_column(
        "clasica_auto_delete_settings",
        sa.Column("unchanged_days", sa.Integer(), nullable=False, server_default=str(DEFAULT_UNCHANGED_DAYS)),
    )
    op.add_column("clasica_auto_delete_overrides", sa.Column("unchanged_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("clasica_auto_delete_overrides", "unchanged_days")
    op.drop_column("clasica_auto_delete_settings", "unchanged_days")
