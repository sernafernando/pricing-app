"""A physical unit of a product that needs a serial, with the maker's number (odoo-roadmap I, "Seriar productos").

THE RULE: the units in stock are not a number somebody types, they are the count of these rows
(`app.services.serial_units.stock`). A unit taken out keeps its row, with who and when: that is its history. GBP's own
serials stay in `tb_item_serials`, and nothing here changes them.
"""

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.sql import func

from app.core.database import Base


class SerialUnit(Base):
    __tablename__ = "serial_units"

    id = Column(Integer, primary_key=True)
    # No foreign key: it is GBP's `item_id`, and its table is a mirror.
    item_id = Column(Integer, nullable=False)
    serial = Column(String(100), nullable=False)

    # The purchase line it arrived on (the identity `pedido_compra_ingresos` uses).
    pedido_id = Column(BigInteger, ForeignKey("pedidos_compra.id", ondelete="SET NULL"), nullable=True)
    oc_comp_id = Column(Integer, nullable=True)
    oc_bra_id = Column(Integer, nullable=True)
    oc_poh_id = Column(BigInteger, nullable=True)
    pod_id = Column(BigInteger, nullable=True)

    # Or the line of an order made in Pricing (`supplier_order`). Then the five above are empty, never both.
    supplier_order_id = Column(BigInteger, ForeignKey("supplier_orders.id", ondelete="RESTRICT"), nullable=True)
    supplier_order_line_id = Column(
        BigInteger, ForeignKey("supplier_order_lines.id", ondelete="RESTRICT"), nullable=True
    )

    # GBP's record of a unit nobody loaded here: scanned in a sale, and GBP said it was free. It is not Pricing's stock.
    # Loading it from its purchase makes it Pricing's, and this goes back to empty.
    gbp_is_id = Column(BigInteger, nullable=True)

    # The user is the session's; the operator, whoever typed the PIN on that shared computer. Nobody loaded the trial
    # products' ones: they came with a migration.
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    operador_id = Column(Integer, ForeignKey("operadores.id", ondelete="RESTRICT"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    removed_at = Column(DateTime(timezone=True), nullable=True)
    removed_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    removed_operador_id = Column(Integer, ForeignKey("operadores.id", ondelete="RESTRICT"), nullable=True)

    __table_args__ = (
        CheckConstraint("serial = trim(serial) AND serial <> ''", name="ck_serial_units_serial"),
        CheckConstraint("(removed_at IS NULL) = (removed_by_id IS NULL)", name="ck_serial_units_removed"),
        CheckConstraint(
            "(supplier_order_id IS NULL) = (supplier_order_line_id IS NULL) AND (supplier_order_id IS NULL OR "
            "(pedido_id IS NULL AND oc_comp_id IS NULL AND oc_bra_id IS NULL AND oc_poh_id IS NULL AND pod_id IS NULL))",
            name="ck_serial_units_origin",
        ),
        # One unit per number among all the products; a number taken out can be loaded again.
        Index(
            "uq_serial_units_serial",
            text("upper(serial)"),
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
            sqlite_where=text("removed_at IS NULL"),
        ),
        Index("ix_serial_units_item_id", "item_id"),
        Index("ix_serial_units_pedido_id", "pedido_id"),
        Index("ix_serial_units_supplier_order_id", "supplier_order_id"),
        Index("ix_serial_units_supplier_order_line_id", "supplier_order_line_id"),
    )
