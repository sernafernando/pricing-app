"""
PedidoCompraSobrante — units received on an OC line above what the OC now asks for (Compras, owner 15/12).

When GBP lowers a line below what was already received (or deletes a line that has receipts), the line takes
GBP's quantity and the excess (received - new quantity) is recorded here, one row per OC line, so the receipts stay
linked and the deposit balance (quantity - received + sobrante) never goes negative.

Written by "Actualizar OC" and the purchase-order cron (``oc_recibido.sobrante`` / ``oc_recibido.fijar_sobrante``). Depósito sees them but
cannot edit or delete them: only holders of ``administracion.actualizar_oc_controlada`` can.
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.core.database import Base


class PedidoCompraSobrante(Base):
    """Excess received units on one OC line."""

    __tablename__ = "pedido_compra_sobrantes"

    id = Column(BigInteger, primary_key=True)
    oc_comp_id = Column(Integer, nullable=False)
    oc_bra_id = Column(Integer, nullable=False)
    oc_poh_id = Column(BigInteger, nullable=False)
    pod_id = Column(BigInteger, nullable=False)
    item_id = Column(Integer, nullable=True)
    cantidad = Column(Numeric(18, 6), nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("cantidad > 0", name="ck_pcs_cantidad_positiva"),
        UniqueConstraint("oc_comp_id", "oc_bra_id", "oc_poh_id", "pod_id", name="uq_pcs_linea"),
    )

    def __repr__(self) -> str:
        return f"<PedidoCompraSobrante(oc_poh_id={self.oc_poh_id}, pod_id={self.pod_id}, cantidad={self.cantidad})>"
