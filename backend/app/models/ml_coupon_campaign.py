"""ML's seller coupon campaigns as the worker last read them (ml-coupon-campaigns S2).

One row per `SELLER_COUPON_CAMPAIGN` of the seller, keyed by the number of its `C-MLA…` id (`campaign_id`, the key
coupon contributions use). ML lists only the live campaigns: a row is never deleted, so a campaign ML no longer
returns keeps the figures of its last sync (`synced_at`). `budget - remaining_budget` is what ML says was spent.

`tienda` is the store the campaign runs in (`ml_tiendas_oficiales.nombre`): ML's campaign API has no store field (every
campaign lists the seller's whole catalog), so it is recorded by hand: the migration sets it for the December 2026
campaigns and for the finished October/November ones it seeds (negative `campaign_id`, `SEED-…` `ml_id`, no `body`:
ML's API never lists a finished campaign). NULL: unknown, any store's lines may take it.
Those seeded campaigns carry one ML figure, `used_coupons`: the count of ML's coupon screen as the owner copied it
(migration 20270177). It decides ties; with no budget figures, nothing of it is shown as ML's.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.database import Base


class MlCouponCampaign(Base):
    __tablename__ = "ml_coupon_campaigns"

    campaign_id = Column(BigInteger, primary_key=True, autoincrement=False)
    ml_id = Column(String(40), nullable=False, unique=True)
    seller_id = Column(BigInteger, nullable=False)
    name = Column(String(200), nullable=False)
    status = Column(String(40), nullable=True)
    sub_type = Column(String(40), nullable=True)
    percentage = Column(Numeric(6, 2), nullable=True)
    max_discount = Column(Numeric(14, 2), nullable=True)  # ML's `max_purchase_amount`: the cap of one coupon
    min_purchase_amount = Column(Numeric(14, 2), nullable=True)
    start_date = Column(DateTime(timezone=True), nullable=True)
    finish_date = Column(DateTime(timezone=True), nullable=True)
    budget = Column(Numeric(16, 2), nullable=True)
    remaining_budget = Column(Numeric(16, 2), nullable=True)
    used_coupons = Column(Integer, nullable=True)
    tienda = Column(String(100), nullable=True)
    body = Column(JSONB, nullable=True)
    first_seen_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    synced_at = Column(DateTime(timezone=True), nullable=False)


class MlCouponAssignment(Base):
    """A manual pick of the campaign of one seller-funded coupon line (owner S8): one row per pick, never updated, so
    the table is its audit trail. The newest row of `(order_id, detail_index, item_index)` is the current pick; a NULL
    `campaign_id` puts the line back to "Sin asignar"."""

    __tablename__ = "ml_coupon_assignments"
    __table_args__ = (Index("ix_ml_coupon_assignments_line", "order_id", "detail_index", "item_index", "id"),)

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    order_id = Column(BigInteger, nullable=False)
    detail_index = Column(Integer, nullable=False)
    item_index = Column(Integer, nullable=False)
    campaign_id = Column(BigInteger, nullable=True)
    assigned_by_id = Column(Integer, nullable=False)
    assigned_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
