"""Purchase orders made in Pricing: the new purchases, apart from today's Compras (`pedidos_compra`, whose lines are
GBP's). odoo-roadmap N.

- Test ones only, until the migration: the foreign keys to `trial_suppliers` and `trial_products` make it so.
- No column of paid amounts, balances or debt: the money lives in Odoo.
- The states keep the names of today's Compras, so its screens work the same.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import false, func, true

from app.core.database import Base
from app.models.trial_product import FIRST_TRIAL_ITEM

DRAFT = "borrador"
PENDING = "pendiente_aprobacion"
APPROVED = "aprobado"
REJECTED = "rechazado"
CANCELLED = "cancelado"
# Approved, to be paid later: it can be received before that.
ON_ACCOUNT = "en_cuenta_corriente"
STATES = (DRAFT, PENDING, APPROVED, REJECTED, CANCELLED, ON_ACCOUNT)

# The reception is apart from the state, so it never hides how the order is paid.
RECEIVED = "recibido"
MISSING = "con_faltantes"
CONTROLLED = "controlado"
RECEPTION = (RECEIVED, MISSING, CONTROLLED)

# Two steps, as today: what arrives, and then the count.
ARRIVAL = "arrival"
COUNT = "count"


class TrialSupplier(Base):
    """An invented supplier. In a table of its own, so no list of the real ones can show it."""

    __tablename__ = "trial_suppliers"

    id = Column(Integer, primary_key=True, autoincrement=False)
    name = Column(String(255), nullable=False, unique=True)
    active = Column(Boolean, nullable=False, default=True, server_default=true())

    __table_args__ = (CheckConstraint(f"id >= {FIRST_TRIAL_ITEM}", name="ck_trial_suppliers_id"),)


class SupplierOrder(Base):
    __tablename__ = "supplier_orders"

    id = Column(BigInteger, primary_key=True)
    number = Column(String(32), nullable=False, unique=True)
    company_id = Column(Integer, ForeignKey("empresas.id", ondelete="RESTRICT"), nullable=False)
    supplier_id = Column(Integer, ForeignKey("trial_suppliers.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String(24), nullable=False, default=DRAFT, server_default=DRAFT)
    currency = Column(String(3), nullable=False)
    # Pesos per dollar; NULL in pesos, or when the day's rate was not loaded yet.
    exchange_rate = Column(Numeric(18, 6), nullable=True)
    # The sum of its lines, never typed.
    net = Column(Numeric(18, 2), nullable=False)
    vat = Column(Numeric(18, 2), nullable=False)
    total = Column(Numeric(18, 2), nullable=False)
    payment_terms = Column(String(200), nullable=True)
    payment_date = Column(Date, nullable=True)
    needs_pickup = Column(Boolean, nullable=False, default=False, server_default=false())
    invoice_number = Column(String(50), nullable=True)
    invoice_documents = Column(String(500), nullable=True)
    order_documents = Column(String(500), nullable=True)
    notes = Column(Text, nullable=True)
    created_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    approved_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    # NULL until all of it arrived.
    reception = Column(String(16), nullable=True)
    # Who follows the missing units; NULL is who made the order.
    responsible_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    missing_resolved_at = Column(DateTime(timezone=True), nullable=True)
    # The cancelled order this one corrects. Unique: an order is corrected once.
    corrects_id = Column(BigInteger, ForeignKey("supplier_orders.id", ondelete="RESTRICT"), nullable=True, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    company = relationship("Empresa")
    supplier = relationship("TrialSupplier")
    created_by = relationship("Usuario", foreign_keys=[created_by_id])
    approved_by = relationship("Usuario", foreign_keys=[approved_by_id])
    responsible = relationship("Usuario", foreign_keys=[responsible_id])
    lines = relationship("SupplierOrderLine", order_by="SupplierOrderLine.id", cascade="all, delete-orphan")
    events = relationship("SupplierOrderEvent", order_by="SupplierOrderEvent.id.desc()")
    corrects = relationship("SupplierOrder", remote_side=[id], back_populates="corrected_by")
    corrected_by = relationship("SupplierOrder", back_populates="corrects", uselist=False)

    __table_args__ = (
        CheckConstraint(f"status IN ({', '.join(repr(s) for s in STATES)})", name="ck_supplier_orders_status"),
        CheckConstraint(
            f"reception IN ({', '.join(repr(s) for s in RECEPTION)}) AND status IN ('{APPROVED}', '{ON_ACCOUNT}')"
            " OR reception IS NULL",
            name="ck_supplier_orders_reception",
        ),
        CheckConstraint("currency IN ('ARS', 'USD')", name="ck_supplier_orders_currency"),
        CheckConstraint(
            "exchange_rate IS NULL OR (currency = 'USD' AND exchange_rate > 0)", name="ck_supplier_orders_exchange_rate"
        ),
        CheckConstraint("total > 0 AND total = net + vat", name="ck_supplier_orders_total"),
        Index("ix_supplier_orders_company_id", "company_id"),
        Index("ix_supplier_orders_supplier_id", "supplier_id"),
        Index("ix_supplier_orders_status", "status"),
        Index("ix_supplier_orders_created_by_id", "created_by_id"),
        Index("ix_supplier_orders_approved_by_id", "approved_by_id"),
        Index("ix_supplier_orders_responsible_id", "responsible_id"),
    )


class SupplierOrderLine(Base):
    """One product of an order. Its id is never used again: the reception and the serials will point to it."""

    __tablename__ = "supplier_order_lines"

    id = Column(BigInteger, primary_key=True)
    order_id = Column(BigInteger, ForeignKey("supplier_orders.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(Integer, ForeignKey("trial_products.item_id", ondelete="RESTRICT"), nullable=False)
    # As they were when it was ordered: what was sent to the supplier does not change with the product.
    code = Column(String(100), nullable=False)
    name = Column(String(500), nullable=False)
    vat_rate = Column(Numeric(4, 2), nullable=False)
    # GBP's `stor_id`. No foreign key: its table is a mirror.
    warehouse_id = Column(Integer, nullable=False)
    quantity = Column(Integer, nullable=False)
    # Per unit, without VAT, in the order's currency.
    unit_cost = Column(Numeric(18, 4), nullable=False)
    discount = Column(Numeric(5, 2), nullable=False, default=0, server_default="0")
    # With the discount, without VAT.
    net = Column(Numeric(18, 2), nullable=False)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_supplier_order_lines_quantity"),
        CheckConstraint("unit_cost >= 0", name="ck_supplier_order_lines_unit_cost"),
        CheckConstraint("discount BETWEEN 0 AND 100", name="ck_supplier_order_lines_discount"),
        Index("ix_supplier_order_lines_order_id", "order_id"),
        Index("ix_supplier_order_lines_item_id", "item_id"),
    )


class SupplierOrderEvent(Base):
    """What happened to an order, who did it and when."""

    __tablename__ = "supplier_order_events"

    id = Column(BigInteger, primary_key=True)
    order_id = Column(BigInteger, ForeignKey("supplier_orders.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(48), nullable=False)
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    data = Column(JSONB, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    user = relationship("Usuario")

    __table_args__ = (
        Index("ix_supplier_order_events_order_id", "order_id"),
        Index("ix_supplier_order_events_user_id", "user_id"),
    )


class SupplierOrderAttachment(Base):
    """A file of an order. A correction has rows of its own that name the same file on disk."""

    __tablename__ = "supplier_order_attachments"

    id = Column(BigInteger, primary_key=True)
    # RESTRICT: whoever deletes an order deletes its files from disk first.
    order_id = Column(BigInteger, ForeignKey("supplier_orders.id", ondelete="RESTRICT"), nullable=False)
    name = Column(String(255), nullable=False)
    # Inside COMPRAS_UPLOADS_DIR, never shown.
    path = Column(String(500), nullable=False)
    mime_type = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    kind = Column(String(20), nullable=True)
    uploaded_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    uploaded_by = relationship("Usuario")

    __table_args__ = (
        CheckConstraint(
            "kind IN ('factura', 'presupuesto', 'comprobante', 'otro')", name="ck_supplier_order_attachments_kind"
        ),
        Index("ix_supplier_order_attachments_order_id", "order_id"),
        Index("ix_supplier_order_attachments_path", "path"),
        Index("ix_supplier_order_attachments_uploaded_by_id", "uploaded_by_id"),
    )


class SupplierOrderReceipt(Base):
    """Units of a line that arrived, or that were counted. Undoing a step deletes its rows; the history keeps it."""

    __tablename__ = "supplier_order_receipts"

    id = Column(BigInteger, primary_key=True)
    line_id = Column(BigInteger, ForeignKey("supplier_order_lines.id", ondelete="RESTRICT"), nullable=False)
    step = Column(String(8), nullable=False)
    quantity = Column(Integer, nullable=False)
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"step IN ('{ARRIVAL}', '{COUNT}')", name="ck_supplier_order_receipts_step"),
        CheckConstraint("quantity > 0", name="ck_supplier_order_receipts_quantity"),
        Index("ix_supplier_order_receipts_line_id", "line_id"),
        Index("ix_supplier_order_receipts_user_id", "user_id"),
    )


class SupplierOrderTrash(Base):
    """An order deleted for good, as it was. It can't be brought back."""

    __tablename__ = "supplier_order_trash"

    id = Column(BigInteger, primary_key=True)
    number = Column(String(32), nullable=False, unique=True)
    status = Column(String(24), nullable=False)
    reason = Column(Text, nullable=False)
    # The whole detail, with its lines, its history and the names of its files.
    snapshot = Column(JSONB, nullable=False)
    deleted_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    deleted_by = relationship("Usuario")

    __table_args__ = (Index("ix_supplier_order_trash_deleted_by_id", "deleted_by_id"),)
