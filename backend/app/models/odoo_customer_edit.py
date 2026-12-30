"""What a person changed in a customer and still has to reach its Odoo contact, with that person's own key
(`services/odoo/customer_edits`)."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)

from app.core.database import Base

EDITED_FIELDS = ("name", "email", "phone", "street", "city", "zip")


class OdooCustomerEdit(Base):
    """One row per customer and field of its contact, of the last person who changed it. Deleted once it is in Odoo."""

    __tablename__ = "odoo_customer_edits"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    pricing_cust_id = Column(Integer, nullable=False)
    field = Column(String(10), nullable=False)
    # What they left there ('' when emptied). Once Pricing has another one (GBP changed it), it is no longer theirs.
    value = Column(Text, nullable=False)
    # Whose key it goes with. NULL: that user was deleted, and it waits until somebody takes it.
    sender_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    attempts = Column(SmallInteger, nullable=False, server_default="0", default=0)
    next_attempt_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    last_error = Column(String(300), nullable=True)

    __table_args__ = (
        UniqueConstraint("pricing_cust_id", "field", name="uq_odoo_customer_edits_customer_field"),
        CheckConstraint(
            "field IN (" + ", ".join(f"'{f}'" for f in EDITED_FIELDS) + ")", name="ck_odoo_customer_edits_field"
        ),
    )

    def __repr__(self) -> str:
        return f"<OdooCustomerEdit(pricing_cust_id={self.pricing_cust_id}, field={self.field})>"
