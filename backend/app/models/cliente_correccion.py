"""Contact data of a GBP customer corrected in Pricing, field by field (owner, 23/12): a correction stands while GBP
keeps the value it had then; if GBP changes that field afterwards, the newer one enters and the correction is kept
here as replaced. The rule `cliente_condicion_iva` already follows for the IVA condition."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text, func, text

from app.core.database import Base

# What `PATCH /clientes/{id}` edits.
CAMPOS_EDITABLES = (
    "cust_name",
    "cust_email",
    "cust_phone1",
    "cust_cellphone",
    "cust_address",
    "cust_city",
    "cust_zip",
)


class ClienteCorreccion(Base):
    """One row per corrected field; at most one in force (`reemplazada_el` NULL) per customer and field. The value in
    force is also in `tb_customer`, which every screen reads. No foreign key to the customer: the mirror's key is
    composite (`comp_id`, `cust_id`), and this is company 1's, as `cliente_condicion_iva`."""

    __tablename__ = "cliente_correcciones"

    id = Column(Integer, primary_key=True)
    cust_id = Column(Integer, nullable=False)
    campo = Column(String(32), nullable=False)
    valor = Column(Text, nullable=True)
    # GBP's value when it was corrected: '' when GBP had none, NULL while it is not known (GBP not read yet).
    valor_gbp = Column(Text, nullable=True)
    # NULL for a correction made before this table existed.
    editado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    editado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # When GBP changed the field afterwards, and to what.
    reemplazada_el = Column(DateTime(timezone=True), nullable=True)
    valor_gbp_nuevo = Column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "campo IN (" + ", ".join(f"'{c}'" for c in CAMPOS_EDITABLES) + ")", name="ck_cliente_correcciones_campo"
        ),
        Index(
            "uq_cliente_correcciones_vigente",
            "cust_id",
            "campo",
            unique=True,
            postgresql_where=text("reemplazada_el IS NULL"),
            sqlite_where=text("reemplazada_el IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<ClienteCorreccion(cust_id={self.cust_id}, campo={self.campo}, vigente={self.reemplazada_el is None})>"
