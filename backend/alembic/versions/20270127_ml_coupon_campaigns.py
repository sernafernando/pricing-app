"""ML seller coupon campaigns (ml-coupon-campaigns T1): the table `ml_coupon_campaigns`, the stored copy of each
`SELLER_COUPON_CAMPAIGN` the worker reads from ML (budget, remaining budget, used coupons, last sync). ML lists only
the live campaigns, so a row is never deleted: a campaign ML no longer returns keeps its last values. The
contributions' `channel` check gains `coupon`, so a coupon campaign takes its aportes in
`ml_ads_campaign_contributions` like an Ads campaign (`campaign_id` = the number of its `C-MLA…` id, `advertiser_id`
= the seller). A new table and a wider check: no existing data changes. The downgrade deletes the `coupon`
contributions before narrowing the check back (they cannot exist without it).

`ml_coupon_assignments` (owner S8) keeps the manual picks of a coupon line's campaign, one row per pick (who and
when, never updated), so the table is its own audit trail; the newest row of a line is the current pick (a NULL
`campaign_id` puts it back to "Sin asignar").

Revision ID: 20270127_ml_coupon_campaigns
Revises: 20270126_costo_d_constante (Costo D, which merges after VFG)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270127_ml_coupon_campaigns"
down_revision: Union[str, None] = "20270113_whatsapp_carpetas"  # PROVISIONAL: 20270126_costo_d_constante once it merges
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ml_coupon_campaigns"
CONTRIBUTIONS = "ml_ads_campaign_contributions"
CHANNEL_CHECK = "ck_ml_ads_campaign_contributions_channel"
ASSIGNMENTS = "ml_coupon_assignments"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("campaign_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("ml_id", sa.String(40), nullable=False),
        sa.Column("seller_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(40), nullable=True),
        sa.Column("sub_type", sa.String(40), nullable=True),
        sa.Column("percentage", sa.Numeric(6, 2), nullable=True),
        sa.Column("max_discount", sa.Numeric(14, 2), nullable=True),
        sa.Column("min_purchase_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finish_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("budget", sa.Numeric(16, 2), nullable=True),
        sa.Column("remaining_budget", sa.Numeric(16, 2), nullable=True),
        sa.Column("used_coupons", sa.Integer(), nullable=True),
        sa.Column("body", postgresql.JSONB(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("ml_id", name="uq_ml_coupon_campaigns_ml_id"),
    )
    op.create_table(
        ASSIGNMENTS,
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("detail_index", sa.Integer(), nullable=False),
        sa.Column("item_index", sa.Integer(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=True),
        sa.Column("assigned_by_id", sa.Integer(), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ml_coupon_assignments_line", ASSIGNMENTS, ["order_id", "detail_index", "item_index", "id"])
    op.drop_constraint(CHANNEL_CHECK, CONTRIBUTIONS, type_="check")
    op.create_check_constraint(CHANNEL_CHECK, CONTRIBUTIONS, "channel IN ('product_ads', 'display', 'coupon')")


def downgrade() -> None:
    op.execute(f"DELETE FROM {CONTRIBUTIONS} WHERE channel = 'coupon'")
    op.drop_constraint(CHANNEL_CHECK, CONTRIBUTIONS, type_="check")
    op.create_check_constraint(CHANNEL_CHECK, CONTRIBUTIONS, "channel IN ('product_ads', 'display')")
    op.drop_table(ASSIGNMENTS)
    op.drop_table(TABLE)
