"""What we charge for a shipment (odoo-roadmap J). What it costs us is another table: `logistica_costo_cordon`."""

from sqlalchemy import (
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
    false,
    func,
)

from app.core.database import Base

# As `cp_cordones` writes them.
ZONES = ("CABA", "Cordón 1", "Cordón 2", "Cordón 3")
# Those of `services/preparacion_etiquetas/clasificacion`.
SIZES = ("chico", "mediano", "grande")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ShippingPrice(Base):
    """One price typed in Config Operaciones. Never changed: another one takes its place from its date."""

    __tablename__ = "shipping_prices"

    id = Column(Integer, primary_key=True)
    zone = Column(String(20), nullable=False)
    size = Column(String(10), nullable=False)
    # In pesos, with VAT.
    price = Column(Numeric(12, 2), nullable=False)
    valid_from = Column(Date, nullable=False)
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(_in("zone", ZONES), name="ck_shipping_prices_zone"),
        CheckConstraint(_in("size", SIZES), name="ck_shipping_prices_size"),
        CheckConstraint("price > 0", name="ck_shipping_prices_price"),
        Index("ix_shipping_prices_zone_size", "zone", "size", "valid_from"),
        Index("ix_shipping_prices_user_id", "user_id"),
    )


class SaleShippingCharge(Base):
    """What a sale charges for one of its shipments, behind its line (`ventas_pedido_lineas.shipment_id`). The lines are
    written again each time the sale is saved; this stays. It goes away with its shipment."""

    __tablename__ = "sale_shipping_charges"

    shipment_id = Column(Integer, ForeignKey("etiquetas_envio.id", ondelete="CASCADE"), primary_key=True)
    # What the price came from. NULL: unknown, and the price was typed.
    zone = Column(String(20), nullable=True)
    size = Column(String(10), nullable=True)
    # A person chose the size: the products do not change it.
    size_by_hand = Column(Boolean, nullable=False, default=False, server_default=false())
    # In pesos, with VAT. Also what is not charged when it was waived. NULL only there: nobody knew it.
    price = Column(Numeric(12, 2), nullable=True)
    # Typed by a person: the table does not change it.
    price_by_hand = Column(Boolean, nullable=False, default=False, server_default=false())
    waived_at = Column(DateTime(timezone=True), nullable=True)
    waived_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        CheckConstraint("price > 0", name="ck_sale_shipping_charges_price"),
        CheckConstraint("price IS NOT NULL OR waived_at IS NOT NULL", name="ck_sale_shipping_charges_known"),
        Index("ix_sale_shipping_charges_waived_by_id", "waived_by_id"),
    )
