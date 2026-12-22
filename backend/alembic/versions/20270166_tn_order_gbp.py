"""tn_order_gbp: the shadow of "Pricing creates each Tienda Nube order in GBP" (one row per TN order)

Revision ID: 20270166_tn_order_gbp
Revises: 20270165_tn_orders_mirror_bigint
Create Date: 2026-12-21

A NEW, empty table; no existing data changes. Each row keeps the GBP order Pricing WOULD send for a TN order (`payload`)
and its comparison with the order GBP's own TN module created (`comparison`). Nothing is ever sent to GBP or Tienda
Nube from it: it is written only by the worker job `tienda_nube.orders_shadow`.

- `state`: built | review | skipped. `comparison_status`: match | diff | gbp_missing | pending.
- `tn_order_id` is BIGINT: TN order ids are above int4 since 2026-12-10.
- `payload`, `comparison` and `would_actions` carry no personal data (no name, email, phone or document number).

The downgrade drops the table.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270166_tn_order_gbp"
down_revision: Union[str, None] = "20270165_tn_orders_mirror_bigint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "tn_order_gbp"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table(_TABLE):
        return
    op.create_table(
        _TABLE,
        sa.Column("tn_order_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("review_reasons", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("target_ssos_id", sa.Integer(), nullable=True),
        sa.Column("payment_kind", sa.String(24), nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tn_updated_at_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gbp_soh_id", sa.BigInteger(), nullable=True),
        sa.Column("gbp_bra_id", sa.Integer(), nullable=True),
        sa.Column("comparison_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comparison", postgresql.JSONB(), nullable=True),
        sa.Column("compared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("would_actions", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("state IN ('built', 'review', 'skipped')", name="ck_tn_order_gbp_state"),
        sa.CheckConstraint(
            "comparison_status IN ('match', 'diff', 'gbp_missing', 'pending')",
            name="ck_tn_order_gbp_comparison_status",
        ),
    )
    op.create_index("ix_tn_order_gbp_state", _TABLE, ["state"])
    op.create_index("ix_tn_order_gbp_comparison_status", _TABLE, ["comparison_status"])
    op.create_index("ix_tn_order_gbp_tn_updated_at_seen", _TABLE, ["tn_updated_at_seen"])


def downgrade() -> None:
    op.drop_index("ix_tn_order_gbp_tn_updated_at_seen", table_name=_TABLE)
    op.drop_index("ix_tn_order_gbp_comparison_status", table_name=_TABLE)
    op.drop_index("ix_tn_order_gbp_state", table_name=_TABLE)
    op.drop_table(_TABLE)
