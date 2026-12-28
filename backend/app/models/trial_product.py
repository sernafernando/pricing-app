"""Trial products (odoo-roadmap J, part 3): invented ones to try a sale, its serials and its invoice without touching an
official product or its stock.

- In a table of their own, so no list, metric, stock count or export of the real ones can see them.
- Numbered from `FIRST_TRIAL_ITEM`, far from GBP's `item_id`: `services/trial_products.is_trial` tells them by number.
- A PC is a product with parts, and what can be built comes from them: it has no units of its own.
- The rows are created by the migration 20270204; there is no screen to edit them.

`ProductSerial`: the units that have a number of their own, of a trial product today. GBP's stay in `tb_item_serials`.
"""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.sql import false, func, true

from app.core.database import Base

FIRST_TRIAL_ITEM = 900_000_001


class TrialProduct(Base):
    __tablename__ = "trial_products"

    item_id = Column(Integer, primary_key=True, autoincrement=False)
    code = Column(String(100), nullable=False, unique=True)
    name = Column(String(500), nullable=False)
    ean = Column(String(13), nullable=False, unique=True)
    vat = Column(Numeric(4, 2), nullable=False)
    # In pesos per unit, without VAT.
    cost = Column(Numeric(18, 2), nullable=False)
    price = Column(Numeric(18, 2), nullable=False)
    # The ones that arrived and are here; NULL: unlimited, or built from its parts. With serials, only those that have
    # theirs are stock and can be sold: the stock is the count of its serials that are not sold, never this number.
    units = Column(Integer, nullable=True)
    needs_serial = Column(Boolean, nullable=False, default=False, server_default=false())
    active = Column(Boolean, nullable=False, default=True, server_default=true())

    __table_args__ = (
        CheckConstraint(f"item_id >= {FIRST_TRIAL_ITEM}", name="ck_trial_products_item_id"),
        CheckConstraint("units >= 0", name="ck_trial_products_units"),
        CheckConstraint("vat IN (10.5, 21)", name="ck_trial_products_vat"),
    )


class TrialProductPart(Base):
    __tablename__ = "trial_product_parts"

    item_id = Column(Integer, ForeignKey("trial_products.item_id", ondelete="CASCADE"), primary_key=True)
    part_item_id = Column(Integer, ForeignKey("trial_products.item_id", ondelete="CASCADE"), primary_key=True)
    quantity = Column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_trial_product_parts_quantity"),
        CheckConstraint("part_item_id <> item_id", name="ck_trial_product_parts_not_itself"),
        Index("ix_trial_product_parts_part_item_id", "part_item_id"),
    )


class ProductSerial(Base):
    __tablename__ = "product_serials"

    id = Column(Integer, primary_key=True)
    # No foreign key: a real product's is GBP's `item_id`, and its table is a mirror.
    item_id = Column(Integer, nullable=False)
    serial = Column(String(100), nullable=False)
    # It already left in a sale.
    sold = Column(Boolean, nullable=False, default=False, server_default=false())
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("serial = trim(serial) AND serial <> ''", name="ck_product_serials_serial"),
        Index("uq_product_serials_serial", text("upper(serial)"), unique=True),
        Index("ix_product_serials_item_id", "item_id"),
    )
