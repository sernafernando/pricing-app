"""The AFIP corrector's own data (afip-corrector-pricing): the IVA condition Pricing keeps per customer, and one
historial row per correction.

Owner (22/12): "por ahora corrige solo en pricing" and "si el cliente ya está cargado se corrige antes de pasar el
pedido". The customer may exist only in `tb_customer`, the GBP mirror that every GBP sync overwrites, so the
corrected condition cannot live there: it lives here, keyed by the customer id GBP and Pricing share (`cust_id` =
`odoo_clientes.pricing_cust_id`). When the customer also has its Pricing record (`odoo_clientes`), its
`condicion_fiscal` is corrected too. GBP is never written; creating an `odoo_clientes` row is avoided on purpose
(it would be pushed to Odoo as a partner).
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, Integer, String, func

from app.core.database import Base


class ClienteCondicionIva(Base):
    """One row per customer the corrector has looked at. No foreign key: the customer may exist only in the GBP
    mirror, whose key is composite (`comp_id`, `cust_id`), or only in `odoo_clientes`."""

    __tablename__ = "cliente_condicion_iva"

    cust_id = Column(Integer, primary_key=True, autoincrement=False)
    # The corrected condition, as a GBP fiscal-class label (`tb_fiscal_class.fc_desc`) and its id; NULL while the
    # corrector never changed it (the customer's own condition stands).
    condicion_fiscal = Column(String(255), nullable=True)
    fc_id = Column(Integer, nullable=True)
    # What the customer's own source (`odoo_clientes` / the GBP mirror) held when it was corrected. The correction
    # stands only while the source still holds it: any later change there (a Consumidor Final set by someone, a GBP
    # edit) is a newer decision and wins.
    condicion_origen = Column(String(255), nullable=True)
    # Last time the corrector settled this customer (ARCA answered, or nothing to ask). NULL = never, or ARCA never
    # answered; the corrector asks again after `clientes_condicion_iva.VERIFICAR_CADA`.
    verificada_el = Column(DateTime(timezone=True), nullable=True)
    actualizado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"<ClienteCondicionIva(cust_id={self.cust_id}, condicion_fiscal={self.condicion_fiscal!r})>"


class ClienteCondicionIvaHistorial(Base):
    """One row per IVA condition the corrector changed; nothing else writes this table. No foreign key, for the
    same reason as `ClienteCondicionIva`."""

    __tablename__ = "cliente_condicion_iva_historial"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    cust_id = Column(Integer, nullable=False, index=True)
    # NULL when the customer had no known condition.
    valor_anterior = Column(String(255), nullable=True)
    valor_nuevo = Column(String(255), nullable=False)
    # The condition ARCA derived (`AfipService.derivar_condicion_iva`), the reason for the change.
    condicion_arca = Column(String(64), nullable=False)
    # Where the customer was used (`clientes_condicion_iva.FUENTES`).
    fuente = Column(String(20), nullable=False)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return (
            f"<ClienteCondicionIvaHistorial(cust_id={self.cust_id}, "
            f"{self.valor_anterior!r} -> {self.valor_nuevo!r}, fuente={self.fuente})>"
        )
