"""Customer data seen on Tienda Nube orders for fields our customer record (`tb_customer`, the GBP mirror) has empty
(tn-ventas-directo L60b, design §8). `tb_customer` is never written: the GBP sync owns it. Each row keeps the TN value
with the order it came from and when TN saw it, keyed by our customer id so it survives the move to Odoo.
Written by `app.services.tn_clientes_match.vincular_clientes`."""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, Integer, String, Text, UniqueConstraint

from app.core.database import Base


class ClienteDatoTn(Base):
    __tablename__ = "cliente_datos_tn"
    __table_args__ = (UniqueConstraint("cust_id", "campo", "valor", name="uq_cliente_datos_tn_cust_campo_valor"),)

    id = Column(BigInteger, primary_key=True)
    cust_id = Column(Integer, nullable=False, index=True)
    # email | telefono | direccion
    campo = Column(String(16), nullable=False)
    valor = Column(Text, nullable=False)
    tn_order_id = Column(BigInteger, nullable=False)
    observado_at = Column(DateTime(timezone=True), nullable=False)
