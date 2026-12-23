"""
Modelo para tbCustomer - Clientes (versión reducida)
"""

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, text
from sqlalchemy.sql import func
from app.core.database import Base


class TBCustomer(Base):
    """Tabla de clientes del ERP"""

    __tablename__ = "tb_customer"

    # Primary Keys
    comp_id = Column(Integer, primary_key=True)
    cust_id = Column(Integer, primary_key=True, index=True)

    # Datos básicos
    bra_id = Column(Integer)
    cust_name = Column(String(500))
    cust_name1 = Column(String(500))
    fc_id = Column(Integer)
    cust_taxnumber = Column(String(50), index=True)
    tnt_id = Column(Integer)

    # Dirección
    cust_address = Column(String(500))
    cust_city = Column(String(255))
    cust_zip = Column(String(20))
    country_id = Column(Integer)
    state_id = Column(Integer)

    # Contacto
    cust_phone1 = Column(String(100))
    cust_cellphone = Column(String(100))
    cust_email = Column(String(255))

    # Comercial
    sm_id = Column(Integer)
    sm_id_2 = Column(Integer)
    cust_inactive = Column(Boolean, default=False)
    prli_id = Column(Integer)

    # MercadoLibre
    cust_mercadolibrenickname = Column(String(255))
    cust_mercadolibreid = Column(String(100))

    # GUID para sync híbrido
    cust_gbpcomunityid = Column(String(100), index=True)

    # Fechas de auditoría
    cust_cd = Column(DateTime)
    cust_lastupdate = Column(DateTime)

    # Auditoría local
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # The few customers with an email (mail suggestions, linking a mail): never a scan of the whole table.
    __table_args__ = (
        Index("ix_tb_customer_con_email", "comp_id", "cust_id", postgresql_where=text("cust_email <> ''")),
    )

    def __repr__(self):
        return f"<TBCustomer(cust_id={self.cust_id}, cust_name='{self.cust_name}', cust_taxnumber='{self.cust_taxnumber}')>"
