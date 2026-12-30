"""
Modelo para tbCustomer - Clientes (versión reducida)
"""

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, text
from sqlalchemy.sql import func
from app.core.database import Base


# A customer by phone (`app.services.anura.registro.clientes_de`): the last 6 digits of a field, the same in every written
# form of one phone, and the few fields that may hold several phones, where only the last one ends the field. The
# separators cover those of `app.services.telefonos`, whose `numeros` always decides.
PHONE1_LAST_6 = "right(regexp_replace(cust_phone1, '[^0-9]', '', 'g'), 6)"
CELLPHONE_LAST_6 = "right(regexp_replace(cust_cellphone, '[^0-9]', '', 'g'), 6)"
_SEVERAL = "~ '[/;,|]|[^0-9A-Za-z][yoYO][^0-9A-Za-z]'"
SEVERAL_PHONES = f"(cust_phone1 {_SEVERAL} OR cust_cellphone {_SEVERAL})"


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
        Index("ix_tb_customer_phone1_last_6", text(PHONE1_LAST_6)).ddl_if(dialect="postgresql"),
        Index("ix_tb_customer_cellphone_last_6", text(CELLPHONE_LAST_6)).ddl_if(dialect="postgresql"),
        Index("ix_tb_customer_several_phones", "comp_id", "cust_id", postgresql_where=text(SEVERAL_PHONES)).ddl_if(
            dialect="postgresql"
        ),
    )

    def __repr__(self):
        return f"<TBCustomer(cust_id={self.cust_id}, cust_name='{self.cust_name}', cust_taxnumber='{self.cust_taxnumber}')>"
