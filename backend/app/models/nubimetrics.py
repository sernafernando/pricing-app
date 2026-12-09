"""Nubimetrics answers kept to spare the company's quota (handoffs/nubimetrics-plan.md PR1)."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class NubimetricsCache(Base):
    """One tool answer per tool + arguments (`clave` = sha256 of both), valid until `vence_en`."""

    __tablename__ = "nubimetrics_cache"

    clave = Column(Text, primary_key=True)
    tool = Column(Text, nullable=False)
    argumentos = Column(JSONB, nullable=False)
    respuesta = Column(JSONB, nullable=False)
    obtenido_en = Column(DateTime(timezone=True), nullable=False)
    vence_en = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_nubimetrics_cache_vence_en", "vence_en"),)


class NubimetricsLlamada(Base):
    """Every call sent to Nubimetrics, failed ones too (they spend the quota as well): the daily budget counts them."""

    __tablename__ = "nubimetrics_llamadas"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tool = Column(Text, nullable=False)
    en = Column(DateTime(timezone=True), nullable=False)
    resultado = Column(Text)  # 'ok', 'error', 'limite', 'credenciales'; NULL while the call is in flight

    __table_args__ = (Index("ix_nubimetrics_llamadas_en", "en"),)
