"""Automatic Clásica price deletion (migration 20270162_clasica_auto_delete, odd/tasks/clasica-auto-delete.md).

- `ClasicaAutoDeleteSettings`: the global rule (one row, id=1), edited from the admin menu.
- `ClasicaAutoDeleteOverride`: per-product values; a NULL column means "use the global value".
- `ClasicaPriceDeletion`: one row per deleted Clásica price (automatic or manual), with the prices it removed so the
  deletion can be restored, the markup kept by the configured action and the Clásica price set from it.
"""

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.sql import func

from app.core.database import Base

ACTION_DELETE = "delete"
ACTION_AVERAGE_MARKUP = "average_markup"
ACTION_SAFETY_MARKUP = "safety_markup"
ACTIONS = (ACTION_DELETE, ACTION_AVERAGE_MARKUP, ACTION_SAFETY_MARKUP)

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"

REASON_NO_STOCK = "no_stock"
REASON_PAUSED = "paused"
REASON_UNCHANGED = "unchanged"  # the price did not vary in N days (migration 20270168)
DEFAULT_UNCHANGED_DAYS = 90  # owner 22/12: "arrancalo con 90 días"

KEPT_MARKUP_AVERAGE = "average"
KEPT_MARKUP_SAFETY = "safety"

_ACTION_CHECK = "action IN ('delete', 'average_markup', 'safety_markup')"


class ClasicaAutoDeleteSettings(Base):
    __tablename__ = "clasica_auto_delete_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_clasica_auto_delete_settings_singleton"),
        CheckConstraint(_ACTION_CHECK, name="ck_clasica_auto_delete_settings_action"),
    )

    id = Column(Integer, primary_key=True, default=1)
    stock_days = Column(Integer, nullable=False)
    paused_days = Column(Integer, nullable=False)
    # Days without a price variation after which the Clásica price is deleted; 0 turns the condition off.
    unchanged_days = Column(Integer, nullable=False, default=DEFAULT_UNCHANGED_DAYS, server_default="90")
    action = Column(String(20), nullable=False)
    safety_markup = Column(Numeric(10, 2), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by = Column(Integer, ForeignKey("usuarios.id"), nullable=True)


class ClasicaAutoDeleteOverride(Base):
    __tablename__ = "clasica_auto_delete_overrides"
    __table_args__ = (
        CheckConstraint(f"action IS NULL OR {_ACTION_CHECK}", name="ck_clasica_auto_delete_overrides_action"),
    )

    item_id = Column(Integer, ForeignKey("productos_erp.item_id"), primary_key=True)
    stock_days = Column(Integer, nullable=True)
    paused_days = Column(Integer, nullable=True)
    unchanged_days = Column(Integer, nullable=True)
    action = Column(String(20), nullable=True)
    safety_markup = Column(Numeric(10, 2), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by = Column(Integer, ForeignKey("usuarios.id"), nullable=True)


class ClasicaPriceDeletion(Base):
    __tablename__ = "clasica_price_deletions"
    __table_args__ = (Index("ix_clasica_price_deletions_item_deleted", "item_id", "deleted_at"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    item_id = Column(Integer, ForeignKey("productos_erp.item_id"), nullable=False)
    deleted_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    source = Column(String(10), nullable=False)  # auto | manual
    action = Column(String(20), nullable=False)
    reasons = Column(JSON, nullable=False)  # ["no_stock", "paused"] for automatic deletions, [] for manual ones
    deleted_by = Column(Integer, ForeignKey("usuarios.id"), nullable=True)  # NULL = the daily job

    # The prices the deletion removed (restored as they were) and the Clásica markup they had.
    precio_lista_ml = Column(Float, nullable=True)
    precio_3_cuotas = Column(Numeric(15, 2), nullable=True)
    precio_6_cuotas = Column(Numeric(15, 2), nullable=True)
    precio_9_cuotas = Column(Numeric(15, 2), nullable=True)
    precio_12_cuotas = Column(Numeric(15, 2), nullable=True)
    precio_web_transferencia = Column(Numeric(15, 2), nullable=True)
    markup_calculado = Column(Float, nullable=True)

    # The markup the action keeps: the average of the last 10 ML operations, or the safety markup.
    kept_markup = Column(Numeric(10, 2), nullable=True)
    kept_markup_source = Column(String(10), nullable=True)  # average | safety
    average_sales_count = Column(Integer, nullable=True)  # how many operations the average used (0-10)
    # The Clásica price the action set from the kept markup (NULL: the price was only deleted).
    new_price = Column(Float, nullable=True)

    restored_at = Column(DateTime(timezone=True), nullable=True)
    restored_by = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
