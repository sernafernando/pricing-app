"""The manual shipments (Envíos Flex) tied to a venta por fuera whose document charges no shipping."""

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy import UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base


class VentaFueraEnvio(Base):
    """One invoice and one shipment (`app.services.ventas_fuera_pdf.envios_vinculados`).

    `estado`: 'seguro' (same order number), 'probable' (same customer, near date: somebody has to say), 'confirmado' or
    'rechazado' (somebody said). `costo`: this invoice's part of what the shipment really cost us; NULL while it has no
    real cost. Only 'seguro' and 'confirmado' count. The invoice is GBP's `ct_transaction`, not the operation's id: a
    person's answer outlives a reload of the operation."""

    __tablename__ = "ventas_fuera_envios"

    id = Column(Integer, primary_key=True)
    ct_transaction = Column(BigInteger, nullable=False)
    etiqueta_id = Column(Integer, ForeignKey("etiquetas_envio.id", ondelete="CASCADE"), nullable=False, index=True)
    estado = Column(String(12), nullable=False)
    costo = Column(Numeric(18, 2), nullable=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    decidido_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("ct_transaction", "etiqueta_id", name="uq_ventas_fuera_envios_ct_etiqueta"),
        CheckConstraint(
            "estado IN ('seguro', 'probable', 'confirmado', 'rechazado')", name="ck_ventas_fuera_envios_estado"
        ),
    )
