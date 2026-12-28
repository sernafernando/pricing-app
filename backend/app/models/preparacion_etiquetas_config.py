"""Settings of the Preparación ML labels tab: parcel size cutoffs, the auto-load switch and the days a copy is kept.

One row (id = 1). Every change leaves a row in `preparacion_etiquetas_config_historial`.
"""

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.database import Base

CONFIG_ID = 1


class PreparacionEtiquetasConfig(Base):
    __tablename__ = "preparacion_etiquetas_config"

    id = Column(Integer, primary_key=True)
    chico_max_volumen_cm3 = Column(Numeric(12, 2), nullable=False)
    chico_max_peso_kg = Column(Numeric(10, 3), nullable=False)
    mediano_max_volumen_cm3 = Column(Numeric(12, 2), nullable=False)
    mediano_max_peso_kg = Column(Numeric(10, 3), nullable=False)
    # Any side above this makes the parcel "grande", whatever its volume and weight.
    grande_lado_cm = Column(Numeric(10, 2), nullable=False)
    # On print, register Flex labels in Envíos Flex and Colecta labels in a colecta lote.
    auto_cargar = Column(Boolean, nullable=False, server_default="true")
    # How many days the copy of a printed label is kept (`preparacion_etiqueta_copias`).
    dias_copia = Column(Integer, nullable=False, server_default="7", default=7)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)

    __table_args__ = (CheckConstraint("dias_copia >= 1", name="ck_preparacion_etiquetas_config_dias_copia"),)


class PreparacionEtiquetasConfigHistorial(Base):
    __tablename__ = "preparacion_etiquetas_config_historial"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    cambiado_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    antes = Column(JSONB, nullable=False)
    despues = Column(JSONB, nullable=False)
