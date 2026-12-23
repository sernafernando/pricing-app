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


class NubimetricsCupo(Base):
    """Requests sent to Nubimetrics per period: `periodo` is "d:YYYY-MM-DD" (a day) or "h:YYYY-MM-DDTHH" (an hour),
    Argentina time. A request takes its unit with one conditional UPDATE (`usadas < limit`), so concurrent requests
    can never go past the budget. `fallidas`: logical calls that failed (day rows only)."""

    __tablename__ = "nubimetrics_cupo"

    periodo = Column(Text, primary_key=True)
    usadas = Column(Integer, nullable=False, default=0, server_default="0")
    fallidas = Column(Integer, nullable=False, default=0, server_default="0")
