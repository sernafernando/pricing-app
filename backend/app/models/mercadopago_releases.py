"""Copy of the payments Mercado Pago will release, day by day (handoffs/mercadopago-saldo-pendientes-tarea.md). Only
ids, dates, states, types and amounts: never the payer, the card nor the product."""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Date, DateTime, Integer, Numeric, String

from app.core.database import Base


class MpReleaseDay(Base):
    """One Argentine day of releases. `read_at` is the last time it was read WHOLE; the rows are that reading's."""

    __tablename__ = "mp_release_days"

    day = Column(Date, primary_key=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(String(300), nullable=True)  # why the last reading failed; NULL when it went well


class MpReleasePayment(Base):
    __tablename__ = "mp_release_payments"

    payment_id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=False)
    day = Column(Date, nullable=False, index=True)
    release_at = Column(DateTime(timezone=True), nullable=False)
    status = Column(String(30), nullable=False)
    release_status = Column(String(30), nullable=True)
    operation_type = Column(String(40), nullable=True)
    currency = Column(String(10), nullable=True)
    net_amount = Column(Numeric(17, 2), nullable=True)
    refunded_amount = Column(Numeric(17, 2), nullable=False)
