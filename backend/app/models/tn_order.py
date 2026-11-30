"""Tienda Nube orders read straight from the TN Orders API (tn-ventas-directo, owner L59): Tienda Nube is the source
of truth for its own operations, with no ERP/GBP table in the way. Written only by the worker handler
`tienda_nube.orders` (`app/workers/handlers/tienda_nube_orders.py`) through `app.services.tn_orders_ingestion`.

- `tn_orders`: one row per order. Typed columns for what screens filter or sum on, plus `raw`, the last payload as TN
  sent it. `tn_updated_at` is TN's `updated_at` of that payload: an older or equal payload never overwrites it.
- `tn_order_items`: one row per `products[]` line. `item_id` (our product) is resolved when the line is first stored
  and kept, so a later re-link of the TN variant does not rewrite past sales.
- `tn_order_fulfillments`: TN's fulfillment orders (shipping status and tracking per package).
- `tn_order_events`: append-only history, one row each time a newer payload changed the order.

PR 1 runs in shadow mode: no screen reads these tables yet.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.database import Base

MONEY = Numeric(14, 2)


class TnOrder(Base):
    __tablename__ = "tn_orders"

    tn_order_id = Column(BigInteger, primary_key=True, autoincrement=False)
    number = Column(Integer, nullable=True, unique=True)

    status = Column(String(32), nullable=True)
    payment_status = Column(String(32), nullable=True, index=True)
    shipping_status = Column(String(32), nullable=True)

    tn_created_at = Column(DateTime(timezone=True), nullable=True, index=True)
    tn_updated_at = Column(DateTime(timezone=True), nullable=False, index=True)
    paid_at = Column(DateTime(timezone=True), nullable=True, index=True)
    shipped_at = Column(DateTime(timezone=True), nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancel_reason = Column(Text, nullable=True)

    currency = Column(String(8), nullable=True)
    subtotal = Column(MONEY, nullable=True)
    discount = Column(MONEY, nullable=True)
    discount_coupon = Column(MONEY, nullable=True)
    discount_gateway = Column(MONEY, nullable=True)
    promotional_discount = Column(MONEY, nullable=True)
    shipping_cost_customer = Column(MONEY, nullable=True)
    shipping_cost_owner = Column(MONEY, nullable=True)
    total = Column(MONEY, nullable=True)
    total_paid = Column(MONEY, nullable=True)
    coupon_codes = Column(JSONB, nullable=True)

    gateway = Column(String(64), nullable=True)
    gateway_name = Column(String(128), nullable=True)
    gateway_payment_id = Column(String(128), nullable=True)
    payment_method = Column(String(64), nullable=True)
    card_company = Column(String(64), nullable=True)
    installments = Column(Integer, nullable=True)
    payment_count = Column(Integer, nullable=True)

    shipping_option = Column(Text, nullable=True)
    shipping_option_code = Column(String(128), nullable=True)
    shipping_carrier_name = Column(String(128), nullable=True)
    shipping_pickup_type = Column(String(32), nullable=True)
    shipping_tracking_number = Column(String(128), nullable=True)
    storefront = Column(String(32), nullable=True)

    customer_id = Column(BigInteger, nullable=True)
    contact_name = Column(Text, nullable=True)
    contact_email = Column(Text, nullable=True)
    contact_phone = Column(Text, nullable=True)
    contact_identification = Column(String(64), nullable=True)
    billing_name = Column(Text, nullable=True)
    billing_document_type = Column(String(32), nullable=True)
    note = Column(Text, nullable=True)
    owner_note = Column(Text, nullable=True)

    # Our customer (`tb_customer.cust_id`), linked by `app.services.tn_clientes_match` (L60b). NULL = not linked;
    # `cliente_match_source`: doc | doc_cuit_dni | email | phone | none | ambiguo | error (NULL = never tried).
    cliente_id = Column(Integer, nullable=True, index=True)
    cliente_match_source = Column(String(16), nullable=True)
    cliente_match_confidence = Column(Numeric(3, 2), nullable=True)
    cliente_matched_at = Column(DateTime(timezone=True), nullable=True)

    raw = Column(JSONB, nullable=False)
    ingested_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    refreshed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class TnOrderItem(Base):
    __tablename__ = "tn_order_items"

    tn_order_id = Column(BigInteger, primary_key=True, autoincrement=False)
    tn_line_id = Column(BigInteger, primary_key=True, autoincrement=False)
    product_id = Column(BigInteger, nullable=True)
    variant_id = Column(BigInteger, nullable=True)
    sku = Column(String(100), nullable=True, index=True)
    barcode = Column(String(100), nullable=True)
    name = Column(Text, nullable=True)
    variant_values = Column(JSONB, nullable=True)
    price = Column(MONEY, nullable=True)
    compare_at_price = Column(MONEY, nullable=True)
    quantity = Column(Integer, nullable=False)
    promo_pct = Column(Numeric(7, 2), nullable=True)
    is_gift = Column(Boolean, nullable=True)
    free_shipping = Column(Boolean, nullable=True)
    # `productos_erp.item_id`, NULL when nothing matched. `match_source`: variante | sku | none.
    item_id = Column(Integer, nullable=True, index=True)
    match_source = Column(String(16), nullable=False)


class TnOrderFulfillment(Base):
    __tablename__ = "tn_order_fulfillments"

    fulfillment_id = Column(String(64), primary_key=True)
    tn_order_id = Column(BigInteger, nullable=False, index=True)
    number = Column(String(32), nullable=True)
    status = Column(String(32), nullable=True)
    location_name = Column(Text, nullable=True)
    shipping = Column(JSONB, nullable=True)
    tracking_info = Column(JSONB, nullable=True)


class TnOrderEvent(Base):
    __tablename__ = "tn_order_events"

    id = Column(BigInteger, primary_key=True)
    tn_order_id = Column(BigInteger, nullable=False, index=True)
    # backfill | poll (webhook later)
    source = Column(String(16), nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    tn_updated_at = Column(DateTime(timezone=True), nullable=False)
    status_old = Column(String(32), nullable=True)
    status_new = Column(String(32), nullable=True)
    payment_status_old = Column(String(32), nullable=True)
    payment_status_new = Column(String(32), nullable=True)
    shipping_status_old = Column(String(32), nullable=True)
    shipping_status_new = Column(String(32), nullable=True)
    # NULL for the first sight of an order; else {key: {"old": v, "new": v}} with the FULL values of every changed
    # top-level key, personal data included (owner L63). Never logged; no endpoint exposes it.
    diff = Column(JSONB, nullable=True)
