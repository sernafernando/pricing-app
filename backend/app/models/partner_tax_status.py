"""Own tax registry, part 1: what ARCA says about each customer's and supplier's CUIT (padron-propio-arca).

Owner (23/12): "hay que hacer el padrón propio". Three tables, none of which decides an IVA condition:
- `PartnerTaxStatus`: ARCA's last answer per CUIT, and when it was asked;
- `PartnerTaxReview`: partners whose stored condition differs from ARCA's, for a person to look at;
- `PartnerTaxConfig`: the nightly job's switch (OFF) and its two periods.

The condition an order flow uses is still `clientes_condicion_iva.condicion_iva_efectiva` (customers) and
`proveedor_datos_fiscales.condicion_iva` (suppliers): nothing here replaces or overwrites them.
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)

from app.core.database import Base

CONFIG_ID = 1
DEFAULT_TTL_DAYS = 30
DEFAULT_ACTIVE_DAYS = 90
MAX_DAYS = 365

CUSTOMER = "customer"
SUPPLIER = "supplier"

OPEN = "open"
REVIEWED = "reviewed"

SOURCE_NIGHTLY = "nightly"
SOURCE_CUSTOMER_CARD = "customer_card"
SOURCE_TN_ORDER = "tn_order"
SOURCE_SUPPLIER = "supplier"

REASON_MAX = 300


class PartnerTaxStatus(Base):
    """One row per CUIT (several partners can share it). ARCA's raw answer is not kept: it holds personal data."""

    __tablename__ = "partner_tax_status"
    __table_args__ = (Index("ix_partner_tax_status_active_on", "active_on", "checked_at"),)

    cuit = Column(String(11), primary_key=True)
    # ARCA's condition (`AfipService.derivar_condicion_iva`); NULL when ARCA does not tell, with the reason.
    vat_condition = Column(String(64), nullable=True)
    vat_reason = Column(String(REASON_MAX), nullable=True)
    income_tax = Column(Boolean, nullable=True)
    monotributo_category = Column(String(64), nullable=True)
    key_status = Column(String(32), nullable=True)
    # Where the last answer came from (`SOURCE_*`).
    source = Column(String(20), nullable=True)
    # Last time ARCA answered. A failed attempt only moves `attempted_at` and `last_error`: the known data stays.
    checked_at = Column(DateTime(timezone=True), nullable=True)
    attempted_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(String(40), nullable=True)
    # The last night (Argentine date) the CUIT belonged to an active partner; the nightly job's work list.
    active_on = Column(Date, nullable=True)


class PartnerTaxReview(Base):
    """A partner whose stored IVA condition differs from ARCA's. One row per partner; it is deleted when both agree
    again, and a reviewed row is reopened only when either value changes."""

    __tablename__ = "partner_tax_review"
    __table_args__ = (
        UniqueConstraint("partner_type", "partner_id", name="uq_partner_tax_review_partner"),
        CheckConstraint("partner_type IN ('customer', 'supplier')", name="ck_partner_tax_review_type"),
        CheckConstraint("status IN ('open', 'reviewed')", name="ck_partner_tax_review_status"),
        Index("ix_partner_tax_review_status", "status", "detected_at"),
        Index("ix_partner_tax_review_cuit", "cuit"),
    )

    id = Column(Integer, primary_key=True)
    partner_type = Column(String(10), nullable=False)
    # `tb_customer.cust_id` or `proveedores.id`. No foreign key: the customer mirror's key is composite.
    partner_id = Column(Integer, nullable=False)
    cuit = Column(String(11), nullable=False)
    stored_condition = Column(String(255), nullable=False)
    arca_condition = Column(String(64), nullable=False)
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    status = Column(String(10), nullable=False, default=OPEN, server_default=OPEN)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)


class PartnerTaxConfig(Base):
    """One row (id 1): the switch, OFF until a person turns it on, and the periods. No row reads as the defaults."""

    __tablename__ = "partner_tax_config"

    id = Column(Integer, primary_key=True, autoincrement=False)
    enabled = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    ttl_days = Column(Integer, nullable=False, default=DEFAULT_TTL_DAYS, server_default=str(DEFAULT_TTL_DAYS))
    active_days = Column(Integer, nullable=False, default=DEFAULT_ACTIVE_DAYS, server_default=str(DEFAULT_ACTIVE_DAYS))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    updated_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
