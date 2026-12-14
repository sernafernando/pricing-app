"""Pricing-side customer data on top of GBP (vpf-vendedores-multi PR3, owner L7 and WAHA L10/L14): contact data a
user adds when GBP lacks it, and the vendedor assigned in Pricing to a customer whose GBP vendedor is generic or
empty. Our own tables: never written to GBP. Every change is audited in `auditoria`."""

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.sql import func

from app.core.database import Base


class ClienteContacto(Base):
    """A phone or email of a GBP customer (`cust_id`, company 1) kept by us. `fuente` says where it came from: typed
    by a user (`manual`) or a linked WhatsApp chat's phone (`whatsapp`). A removed one keeps its row
    (`borrado_at`, `borrado_por`); one active row per customer, kind and normalized value."""

    __tablename__ = "clientes_contactos"

    id = Column(Integer, primary_key=True)
    cust_id = Column(Integer, nullable=False, index=True)
    tipo = Column(String(16), nullable=False)
    valor = Column(String(200), nullable=False)
    valor_normalizado = Column(String(200), nullable=False)
    fuente = Column(String(16), nullable=False)
    creado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    borrado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    borrado_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("tipo IN ('telefono', 'email')", name="ck_clientes_contactos_tipo"),
        CheckConstraint("fuente IN ('manual', 'whatsapp', 'mail')", name="ck_clientes_contactos_fuente"),
        Index(
            "uq_clientes_contactos_activo",
            "cust_id",
            "tipo",
            "valor_normalizado",
            unique=True,
            postgresql_where=text("borrado_at IS NULL"),
            sqlite_where=text("borrado_at IS NULL"),
        ),
    )


class ClienteVendedor(Base):
    """The vendedor assigned in Pricing to a GBP customer whose GBP vendedor is generic (`VENDEDORES_GENERICOS`) or
    empty (WAHA L10/L14). Removing the assignment deletes the row (audited)."""

    __tablename__ = "cliente_vendedor"

    cust_id = Column(Integer, primary_key=True)
    sm_id = Column(Integer, nullable=False)
    asignado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    asignado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
