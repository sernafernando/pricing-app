"""
Which postal codes a logistics does NOT do (matrix "Zonas por logística").

Only what is turned off is stored: a logistics without rows does everything, and a new postal code is never held back.
Cordón and barrio are not stored: they are ways to turn many postal codes at once.
"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.database import Base


class LogisticaCpApagado(Base):
    """This logistics does not do this postal code."""

    __tablename__ = "logistica_cp_apagado"

    logistica_id = Column(Integer, ForeignKey("logisticas.id", ondelete="CASCADE"), primary_key=True)
    codigo_postal = Column(String(50), primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LogisticaZonaCambio(Base):
    """One click on the matrix: who turned what on or off, and when."""

    __tablename__ = "logistica_zona_cambios"

    id = Column(Integer, primary_key=True)
    logistica_id = Column(Integer, ForeignKey("logisticas.id", ondelete="CASCADE"), nullable=False)
    hace = Column(Boolean, nullable=False)  # True: turned on; False: turned off
    descripcion = Column(String(200), nullable=False)  # the zone's name at that moment
    codigos_postales = Column(JSONB, nullable=False)  # only the ones that really changed
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (Index("ix_logistica_zona_cambios_created_at", "created_at"),)
