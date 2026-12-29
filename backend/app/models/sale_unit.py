"""The units ticked on a sale by scanning them (odoo-roadmap I, "serials in the order").

- With serial: one row per unit, pointing at it. A unit is in one live sale at most, whatever two people do at once.
- Without: how many were ticked by their EAN, or counted by hand when the box has none (`by_hand`).
- By product, not by line of the sale: saving a draft makes its lines again. A part of a PC is ticked as itself.
- A row taken out stays, with who and when. Annulling the sale takes out all of its rows, unless the boxes left.
- `returned`: it went out in that sale and the customer gave it back. It is taken out too.
"""

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, text
from sqlalchemy.sql import false, func

from app.core.database import Base


class SaleUnit(Base):
    __tablename__ = "sale_units"

    id = Column(Integer, primary_key=True)
    # NULL: the unit left before sales had their units ticked, and nobody wrote down in which one.
    sale_id = Column(Integer, ForeignKey("ventas_pedidos.id", ondelete="RESTRICT"), nullable=True)
    # No foreign key: it is GBP's `item_id`, and its table is a mirror.
    item_id = Column(Integer, nullable=False)
    serial_unit_id = Column(Integer, ForeignKey("serial_units.id", ondelete="RESTRICT"), nullable=True)
    quantity = Column(Integer, nullable=False, default=1, server_default=text("1"))
    by_hand = Column(Boolean, nullable=False, default=False, server_default=false())

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    removed_at = Column(DateTime(timezone=True), nullable=True)
    removed_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)

    returned = Column(Boolean, nullable=False, default=False, server_default=false())

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sale_units_quantity"),
        CheckConstraint("serial_unit_id IS NULL OR (quantity = 1 AND NOT by_hand)", name="ck_sale_units_serial"),
        CheckConstraint("sale_id IS NOT NULL OR serial_unit_id IS NOT NULL", name="ck_sale_units_sale"),
        CheckConstraint("NOT returned OR removed_at IS NOT NULL", name="ck_sale_units_returned"),
        Index(
            "uq_sale_units_serial_unit_id",
            "serial_unit_id",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
            sqlite_where=text("removed_at IS NULL"),
        ),
        Index("ix_sale_units_sale_id", "sale_id"),
    )
