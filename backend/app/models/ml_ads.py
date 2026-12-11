"""Mercado Libre Product Ads facts (ml-billing-balance, PR 1a; design "Schema", D1-D2).

Days are ad days in the account's local (Argentina) calendar:

- `ml_ads_day_ledger`: one row per (source, advertiser, day) saying whether that day was fetched. A
  missing ledger row means "not fetched"; a missing fact row on a ledgered day means zero (owner Q4).
- `ml_ads_ad_group_days`: the ad-group grain of a day, with the drill status of its `/ads` pages.
- `ml_ads_item_days`: the (ad group, item) grain, the one the Board joins on.
- `ml_ads_display_campaign_days` and `ml_ads_brand_days`: account-level Display and Brand Ads (PR 3), never MLA-level.
- `ml_ads_display_campaigns`: the latest Display campaign catalog, as `display/campaigns` lists it.
- `ml_ads_campaigns` (latest catalog, not per day) and `ml_ads_campaign_days` (metrics per day): the Product Ads
  campaigns that the day's `campaigns/search` call lists.

Money is `Numeric(16, 2)` built from `Decimal(str(value))`; payloads are kept in `raw`. No table stores
a sum that this system computed (ADS-4): ML's own reported figures (`summary_cost`, a group's `cost`)
are facts, sums over rows are queries.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.database import Base

LEDGER_STATUSES = ("fetching", "refetch", "closed", "mismatch", "error", "unavailable")
DRILL_STATUSES = ("not_needed", "pending", "done", "mismatch")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class MlAdsDayLedger(Base):
    """Cursor and audit of one (source, advertiser, day): 'product_ads' now; 'display' and 'brand_ads' (PR 3)."""

    __tablename__ = "ml_ads_day_ledger"

    source = Column(String(20), primary_key=True)
    advertiser_id = Column(BigInteger, primary_key=True)
    day = Column(Date, primary_key=True)

    status = Column(String(16), nullable=False)
    groups_offset = Column(Integer, nullable=False, server_default="0", default=0)
    summary_cost = Column(Numeric(16, 2), nullable=True)  # ML's reported day total
    summary_raw = Column(JSONB, nullable=True)  # ML's `metrics_summary`, untouched
    attempts = Column(Integer, nullable=False, server_default="0", default=0)
    attempts_day = Column(Date, nullable=True)
    mismatch_laps = Column(Integer, nullable=False, server_default="0", default=0)
    last_error = Column(Text, nullable=True)
    fetch_started_at = Column(DateTime(timezone=True), nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    final = Column(Boolean, nullable=False, server_default=text("false"), default=False)

    __table_args__ = (
        CheckConstraint(_in_list("status", LEDGER_STATUSES), name="ck_ml_ads_day_ledger_status"),
        Index(
            "ix_ml_ads_day_ledger_open",
            "source",
            "status",
            postgresql_where=text("status <> 'closed'"),
        ),
    )


class MlAdsAdGroupDay(Base):
    """One ad group's metrics for one day. `drill_status='not_needed'` when its cost is 0 (never drilled)."""

    __tablename__ = "ml_ads_ad_group_days"

    advertiser_id = Column(BigInteger, primary_key=True)
    ad_group_id = Column(BigInteger, primary_key=True)
    day = Column(Date, primary_key=True)

    campaign_id = Column(BigInteger, nullable=True)
    ad_group_type = Column(String(20), nullable=True)
    external_id = Column(String(40), nullable=True)
    cost = Column(Numeric(16, 2), nullable=True)
    direct_amount = Column(Numeric(16, 2), nullable=True)
    indirect_amount = Column(Numeric(16, 2), nullable=True)
    clicks = Column(Integer, nullable=True)
    prints = Column(BigInteger, nullable=True)
    units_quantity = Column(Integer, nullable=True)
    drill_status = Column(String(10), nullable=False)
    ads_offset = Column(Integer, nullable=False, server_default="0", default=0)
    raw = Column(JSONB, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(_in_list("drill_status", DRILL_STATUSES), name="ck_ml_ads_ad_group_days_drill_status"),
        Index("ix_ml_ads_ad_group_days_adv_day_drill", "advertiser_id", "day", "drill_status"),
    )


class MlAdsItemDay(Base):
    """One (ad group, item) pair's metrics for one day. The same MLA on two ad groups is two rows."""

    __tablename__ = "ml_ads_item_days"

    advertiser_id = Column(BigInteger, primary_key=True)
    ad_group_id = Column(BigInteger, primary_key=True)
    item_id = Column(String(30), primary_key=True)
    day = Column(Date, primary_key=True)

    campaign_id = Column(BigInteger, nullable=True)
    cost = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    direct_amount = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    indirect_amount = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    organic_amount = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    clicks = Column(Integer, nullable=False, server_default="0", default=0)
    direct_units = Column(Integer, nullable=False, server_default="0", default=0)
    indirect_units = Column(Integer, nullable=False, server_default="0", default=0)
    organic_units = Column(Integer, nullable=False, server_default="0", default=0)
    prints = Column(BigInteger, nullable=False, server_default="0", default=0)
    raw = Column(JSONB, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (Index("ix_ml_ads_item_days_day_item", "day", "item_id"),)


def item_day_without_campaign(item=MlAdsItemDay):
    """An item row ML reports with no campaign (NULL or 0): no aporte can ever cover it, so its cost comes off whole.

    `item` is `MlAdsItemDay` or an alias of it. The board's KPI and the Aportes view both count these rows through here.
    """
    return or_(item.campaign_id.is_(None), item.campaign_id == 0)


class MlAdsDisplayCampaignDay(Base):
    """Display spend of one campaign on one day (account-level, ADS-9, D11). Never tied to an MLA."""

    __tablename__ = "ml_ads_display_campaign_days"

    advertiser_id = Column(BigInteger, primary_key=True)
    campaign_id = Column(BigInteger, primary_key=True)
    day = Column(Date, primary_key=True)

    consumed_budget = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    prints = Column(BigInteger, nullable=False, server_default="0", default=0)
    clicks = Column(Integer, nullable=False, server_default="0", default=0)
    reach = Column(BigInteger, nullable=False, server_default="0", default=0)
    raw = Column(JSONB, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MlAdsDisplayCampaign(Base):
    """The latest catalog of one Display campaign, as the day step's `display/campaigns` call lists it.

    Keyed by the advertiser whose listing was requested (ADS-3). Dates are naive, as ML sends them; `raw` is the
    whole list entry. Last write wins.
    """

    __tablename__ = "ml_ads_display_campaigns"

    advertiser_id = Column(BigInteger, primary_key=True)
    campaign_id = Column(BigInteger, primary_key=True)

    name = Column(Text, nullable=True)
    type = Column(String(40), nullable=True)
    status = Column(String(40), nullable=True)
    goal = Column(String(40), nullable=True)
    site_id = Column(String(10), nullable=True)
    start_date = Column(DateTime, nullable=True)
    end_date = Column(DateTime, nullable=True)
    raw = Column(JSONB, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MlAdsBrandDay(Base):
    """Brand Ads figures of one advertiser on one day (account-level, informational, ADS-10, D11).

    `cost` is the captured `dashboard.consumed_budget[{x, y}]` value of the day. It is shown, never subtracted.
    """

    __tablename__ = "ml_ads_brand_days"

    advertiser_id = Column(BigInteger, primary_key=True)
    day = Column(Date, primary_key=True)

    cost = Column(Numeric(16, 2), nullable=True)
    prints = Column(BigInteger, nullable=True)
    clicks = Column(Integer, nullable=True)
    raw = Column(JSONB, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MlAdsCampaign(Base):
    """The latest catalog of one Product Ads campaign, as `campaigns/search` lists it (any day's call).

    Keyed by the advertiser that REPORTS it (ADS-3). `raw` is ML's row without `metrics`, which are per day.
    """

    __tablename__ = "ml_ads_campaigns"

    advertiser_id = Column(BigInteger, primary_key=True)
    campaign_id = Column(BigInteger, primary_key=True)

    name = Column(Text, nullable=True)
    status = Column(String(20), nullable=True)
    strategy = Column(String(30), nullable=True)
    channel = Column(String(30), nullable=True)
    budget = Column(Numeric(16, 2), nullable=True)
    daily_budget = Column(Numeric(16, 2), nullable=True)
    automatic_budget = Column(Boolean, nullable=True)
    acos_target = Column(Numeric(10, 2), nullable=True)
    acos_top_search_target = Column(Numeric(10, 2), nullable=True)
    roas_target = Column(Numeric(10, 2), nullable=True)
    salesforce_event_id = Column(BigInteger, nullable=True)
    date_created = Column(DateTime(timezone=True), nullable=True)
    last_updated = Column(DateTime(timezone=True), nullable=True)
    raw = Column(JSONB, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MlAdsCampaignDay(Base):
    """One campaign's metrics for one day, every campaign ML lists (zero days included). Ratios stay in `raw`."""

    __tablename__ = "ml_ads_campaign_days"

    advertiser_id = Column(BigInteger, primary_key=True)
    campaign_id = Column(BigInteger, primary_key=True)
    day = Column(Date, primary_key=True)

    cost = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    direct_amount = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    indirect_amount = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    organic_amount = Column(Numeric(16, 2), nullable=False, server_default="0", default=0)
    clicks = Column(Integer, nullable=False, server_default="0", default=0)
    prints = Column(BigInteger, nullable=False, server_default="0", default=0)
    direct_units = Column(Integer, nullable=False, server_default="0", default=0)
    indirect_units = Column(Integer, nullable=False, server_default="0", default=0)
    units_quantity = Column(Integer, nullable=False, server_default="0", default=0)
    organic_units = Column(Integer, nullable=False, server_default="0", default=0)
    raw = Column(JSONB, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


CONTRIBUTION_KINDS = ("percentage", "fixed_amount")
CONTRIBUTION_SETTLEMENTS = ("full", "refund_difference")
CONTRIBUTION_CHANNELS = ("product_ads", "display", "coupon")


class MlAdsCampaignContribution(Base):
    """A brand's contribution to one campaign over `[date_from, date_to]` (ml-ads-brand-contribution S4).

    `channel` says which ads it covers (ml-ads-display-contributions S2): `product_ads` (a campaign of
    `ml_ads_campaigns`, applied to its item rows) or `display` (a campaign of `ml_ads_display_campaigns`, applied to
    its day rows). A Display contribution with `campaign_id` NULL covers the whole Display account of its advertiser;
    only Display may leave it NULL.
    `coupon` (ml-coupon-campaigns S3) is a seller coupon campaign of `ml_coupon_campaigns`: `campaign_id` is the number
    of its `C-MLA…` id and `advertiser_id` the seller; it covers the seller-funded coupon cost of that campaign's sales.

    Loaded by hand (S2). `percentage` covers that share of each day's cost; `fixed_amount` is money spread over the
    range's days by each day's cost (S5, S6: applied by the Board, not stored here). A fixed amount's `settlement` says
    whether the brand pays it whole (`full`) or only up to the range's spend (`refund_difference`). Ranges of one
    campaign never overlap, nor does a whole-account Display range with a campaign one of the same advertiser
    (rejected by the write API). The audit ids carry no FK so the `ml_ads_*` tables stay
    self-contained (users are deactivated, never deleted).

    A delete is soft (ml-ads-aportes-robust S6): the row keeps who removed it and when (`deleted_by_id`, `deleted_at`,
    always both or neither), and every read filters it out with `CONTRIBUTION_LIVE`.
    """

    __tablename__ = "ml_ads_campaign_contributions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    advertiser_id = Column(BigInteger, nullable=False)
    campaign_id = Column(BigInteger, nullable=True)  # NULL: the whole Display account (channel 'display' only)
    channel = Column(String(16), nullable=False, server_default="product_ads", default="product_ads")
    kind = Column(String(16), nullable=False)
    value = Column(Numeric(16, 2), nullable=False)
    date_from = Column(Date, nullable=False)
    date_to = Column(Date, nullable=False)
    settlement = Column(String(24), nullable=True)
    brand = Column(String(120), nullable=True)
    note = Column(Text, nullable=True)
    created_by_id = Column(Integer, nullable=False)
    updated_by_id = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    deleted_by_id = Column(Integer, nullable=True)

    __table_args__ = (
        CheckConstraint(_in_list("kind", CONTRIBUTION_KINDS), name="ck_ml_ads_campaign_contributions_kind"),
        CheckConstraint(
            "value > 0 AND (kind <> 'percentage' OR value <= 100)", name="ck_ml_ads_campaign_contributions_value"
        ),
        CheckConstraint("date_from <= date_to", name="ck_ml_ads_campaign_contributions_dates"),
        CheckConstraint(
            _in_list("settlement", CONTRIBUTION_SETTLEMENTS), name="ck_ml_ads_campaign_contributions_settlement"
        ),
        CheckConstraint(
            "(kind = 'fixed_amount') = (settlement IS NOT NULL)",
            name="ck_ml_ads_campaign_contributions_settlement_kind",
        ),
        CheckConstraint(_in_list("channel", CONTRIBUTION_CHANNELS), name="ck_ml_ads_campaign_contributions_channel"),
        CheckConstraint(
            "campaign_id IS NOT NULL OR channel = 'display'",
            name="ck_ml_ads_campaign_contributions_channel_campaign",
        ),
        CheckConstraint(
            "(deleted_at IS NULL) = (deleted_by_id IS NULL)", name="ck_ml_ads_campaign_contributions_deleted"
        ),
        Index("ix_ml_ads_campaign_contributions_campaign", "advertiser_id", "campaign_id"),
    )


# The contributions every read counts: not soft-deleted (ml-ads-aportes-robust S6).
CONTRIBUTION_LIVE = MlAdsCampaignContribution.deleted_at.is_(None)
