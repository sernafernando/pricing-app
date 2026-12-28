"""The copy of each label printed from Preparación → Etiquetas ML or from Envíos Flex: the exact ZPL ML gave for one shipment.

One row per shipment: printing it again renews it (`guardada_at`). It is kept `preparacion_etiquetas_config.dias_copia`
days, and `preparacion.copias_etiquetas` (worker, every night) deletes the old ones. The label carries the buyer's name
and address: it is read only with the permission that prints, and never logged.
"""

from sqlalchemy import Column, DateTime, LargeBinary, String
from sqlalchemy.sql import func

from app.core.database import Base


class PreparacionEtiquetaCopia(Base):
    __tablename__ = "preparacion_etiqueta_copias"

    shipment_id = Column(String(50), primary_key=True)
    # UTF-8 bytes and not text: Postgres text refuses a NUL, and this has to be exactly what goes to the Zebra.
    zpl = Column(LargeBinary, nullable=False)
    guardada_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
