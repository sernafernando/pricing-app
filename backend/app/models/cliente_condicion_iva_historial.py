"""One row per IVA condition the AFIP corrector changed in Pricing's own customer data (`odoo_clientes`).

The corrector (`services/clientes_condicion_iva.py`) writes here every time it corrects `condicion_fiscal` on use;
nothing else writes this table. GBP is never written (owner, 22/12: "por ahora corrige solo en pricing").
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String, func

from app.core.database import Base


class ClienteCondicionIvaHistorial(Base):
    __tablename__ = "cliente_condicion_iva_historial"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    pricing_cust_id = Column(
        Integer, ForeignKey("odoo_clientes.pricing_cust_id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Same width as `odoo_clientes.condicion_fiscal`; NULL when the stored condition was empty.
    valor_anterior = Column(String(30), nullable=True)
    valor_nuevo = Column(String(30), nullable=False)
    # The condition ARCA derived (`AfipService.derivar_condicion_iva`), the reason for the change.
    condicion_arca = Column(String(64), nullable=False)
    # Where the customer was used (`clientes_condicion_iva.FUENTES`).
    fuente = Column(String(20), nullable=False)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return (
            f"<ClienteCondicionIvaHistorial(pricing_cust_id={self.pricing_cust_id}, "
            f"{self.valor_anterior!r} -> {self.valor_nuevo!r}, fuente={self.fuente})>"
        )
