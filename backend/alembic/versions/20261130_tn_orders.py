"""tn_orders, tn_order_items, tn_order_fulfillments, tn_order_events (Tienda Nube orders straight from the TN API)

Revision ID: 20261130_tn_orders
Revises: 20261126_combo_componentes_cantidad_negativa
Create Date: 2026-11-30

tn-ventas-directo PR 1 (owner L59: Tienda Nube is the source of truth for its operations, no ERP/GBP). Additive only:
four new tables, written by the worker handler `tienda_nube.orders`; no screen reads them yet (shadow mode). The first
worker run after deploy backfills the whole store history from the API.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "20261130_tn_orders"
down_revision: Union[str, None] = "20261126_combo_componentes_cantidad_negativa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _money(name: str) -> sa.Column:
    return sa.Column(name, sa.Numeric(14, 2), nullable=True)


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "tn_orders",
        sa.Column("tn_order_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("number", sa.Integer(), nullable=True, unique=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("payment_status", sa.String(32), nullable=True),
        sa.Column("shipping_status", sa.String(32), nullable=True),
        _ts("tn_created_at"),
        _ts("tn_updated_at", nullable=False),
        _ts("paid_at"),
        _ts("shipped_at"),
        _ts("closed_at"),
        _ts("cancelled_at"),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=True),
        _money("subtotal"),
        _money("discount"),
        _money("discount_coupon"),
        _money("discount_gateway"),
        _money("promotional_discount"),
        _money("shipping_cost_customer"),
        _money("shipping_cost_owner"),
        _money("total"),
        _money("total_paid"),
        sa.Column("coupon_codes", JSONB(), nullable=True),
        sa.Column("gateway", sa.String(64), nullable=True),
        sa.Column("gateway_name", sa.String(128), nullable=True),
        sa.Column("gateway_payment_id", sa.String(128), nullable=True),
        sa.Column("payment_method", sa.String(64), nullable=True),
        sa.Column("card_company", sa.String(64), nullable=True),
        sa.Column("installments", sa.Integer(), nullable=True),
        sa.Column("payment_count", sa.Integer(), nullable=True),
        sa.Column("shipping_option", sa.Text(), nullable=True),
        sa.Column("shipping_option_code", sa.String(128), nullable=True),
        sa.Column("shipping_carrier_name", sa.String(128), nullable=True),
        sa.Column("shipping_pickup_type", sa.String(32), nullable=True),
        sa.Column("shipping_tracking_number", sa.String(128), nullable=True),
        sa.Column("storefront", sa.String(32), nullable=True),
        sa.Column("customer_id", sa.BigInteger(), nullable=True),
        sa.Column("contact_name", sa.Text(), nullable=True),
        sa.Column("contact_email", sa.Text(), nullable=True),
        sa.Column("contact_phone", sa.Text(), nullable=True),
        sa.Column("contact_identification", sa.String(64), nullable=True),
        sa.Column("billing_name", sa.Text(), nullable=True),
        sa.Column("billing_document_type", sa.String(32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("owner_note", sa.Text(), nullable=True),
        sa.Column("raw", JSONB(), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("refreshed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_tn_orders_payment_status", "tn_orders", ["payment_status"])
    op.create_index("ix_tn_orders_tn_created_at", "tn_orders", ["tn_created_at"])
    op.create_index("ix_tn_orders_tn_updated_at", "tn_orders", ["tn_updated_at"])
    op.create_index("ix_tn_orders_paid_at", "tn_orders", ["paid_at"])

    op.create_table(
        "tn_order_items",
        sa.Column("tn_order_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("tn_line_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("product_id", sa.BigInteger(), nullable=True),
        sa.Column("variant_id", sa.BigInteger(), nullable=True),
        sa.Column("sku", sa.String(100), nullable=True),
        sa.Column("barcode", sa.String(100), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("variant_values", JSONB(), nullable=True),
        _money("price"),
        _money("compare_at_price"),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("promo_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("is_gift", sa.Boolean(), nullable=True),
        sa.Column("free_shipping", sa.Boolean(), nullable=True),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("match_source", sa.String(16), nullable=False),
    )
    op.create_index("ix_tn_order_items_sku", "tn_order_items", ["sku"])
    op.create_index("ix_tn_order_items_item_id", "tn_order_items", ["item_id"])

    op.create_table(
        "tn_order_fulfillments",
        sa.Column("fulfillment_id", sa.String(64), primary_key=True),
        sa.Column("tn_order_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.String(32), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("location_name", sa.Text(), nullable=True),
        sa.Column("shipping", JSONB(), nullable=True),
        sa.Column("tracking_info", JSONB(), nullable=True),
    )
    op.create_index("ix_tn_order_fulfillments_tn_order_id", "tn_order_fulfillments", ["tn_order_id"])

    op.create_table(
        "tn_order_events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("tn_order_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _ts("tn_updated_at", nullable=False),
        sa.Column("status_old", sa.String(32), nullable=True),
        sa.Column("status_new", sa.String(32), nullable=True),
        sa.Column("payment_status_old", sa.String(32), nullable=True),
        sa.Column("payment_status_new", sa.String(32), nullable=True),
        sa.Column("shipping_status_old", sa.String(32), nullable=True),
        sa.Column("shipping_status_new", sa.String(32), nullable=True),
        sa.Column("diff", JSONB(), nullable=True),
    )
    op.create_index("ix_tn_order_events_tn_order_id", "tn_order_events", ["tn_order_id"])


def downgrade() -> None:
    op.drop_table("tn_order_events")
    op.drop_table("tn_order_fulfillments")
    op.drop_table("tn_order_items")
    op.drop_table("tn_orders")
