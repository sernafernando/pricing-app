"""Nubimetrics answers kept to spare the company's quota (handoffs/nubimetrics-plan.md PR1)."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, Text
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

    __table_args__ = (
        Index("ix_nubimetrics_cache_vence_en", "vence_en"),
        Index("ix_nubimetrics_cache_obtenido_en", "obtenido_en"),
    )
