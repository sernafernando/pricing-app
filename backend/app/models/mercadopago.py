"""Mercado Pago transfers (handoffs/mercadopago-transferencias-plan.md): the reports asked to Mercado Pago and the
transfers read from them. Only the transfers are kept, never the rest of the report nor the file."""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    false,
    func,
    text,
)
from sqlalchemy.orm import relationship

from app.core.database import Base

PENDIENTE = "pendiente"  # waiting for the worker
GENERANDO = "generando"  # asked to Mercado Pago (or about to be)
LISTO = "listo"
FALLO = "fallo"
EN_CURSO = (PENDIENTE, GENERANDO)
_EN_CURSO_SQL = text("estado IN ('pendiente', 'generando')")


class MpInforme(Base):
    """One stretch of Argentine days (`desde`..`hasta`, both included) of the releases report."""

    __tablename__ = "mp_informes"

    id = Column(Integer, primary_key=True)
    desde = Column(Date, nullable=False)
    hasta = Column(Date, nullable=False)
    corte_at = Column(DateTime(timezone=True), nullable=False)  # the last instant asked for
    estado = Column(String(12), nullable=False, default=PENDIENTE)
    error = Column(String(300), nullable=True)
    columnas = Column(
        JSON, nullable=True
    )  # the columns the file came with, by Mercado Pago's name: a missing one is "no disponible"
    archivo = Column(String(255), nullable=True)  # the file made for this request: if unread, it is read again
    mp_task_id = Column(BigInteger, nullable=True)  # what Mercado Pago answered when asked to create it
    mp_task_status = Column(String(20), nullable=True)  # its last state there: pending, processing, processed, failed…
    pedido_por_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    pedido_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    generado_at = Column(DateTime(timezone=True), nullable=True)  # when Mercado Pago was asked to create it
    terminado_at = Column(DateTime(timezone=True), nullable=True)

    transferencias = relationship("MpTransferencia", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        # The same stretch is never being made twice, whoever asks.
        Index(
            "uq_mp_informes_en_curso",
            "desde",
            "hasta",
            unique=True,
            postgresql_where=_EN_CURSO_SQL,
            sqlite_where=_EN_CURSO_SQL,
        ),
        Index("ix_mp_informes_desde_hasta", "desde", "hasta"),
        Index("ix_mp_informes_pedido_at", "pedido_at"),
        Index("ix_mp_informes_pedido_por_id", "pedido_por_id"),
    )


class MpTransferencia(Base):
    """`enviada`: a payout of the report. `recibida`: only who sent it; the transfer itself is read live."""

    __tablename__ = "mp_transferencias"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    informe_id = Column(Integer, ForeignKey("mp_informes.id", ondelete="CASCADE"), nullable=False, index=True)
    sentido = Column(String(8), nullable=False)
    mp_id = Column(String(100), nullable=False)
    fecha_at = Column(DateTime(timezone=True), nullable=False)
    importe = Column(Numeric(17, 2), nullable=False)
    devuelta = Column(Boolean, nullable=False, default=False, server_default=false())  # the money came back
    moneda = Column(String(10), nullable=True)
    referencia = Column(String(255), nullable=True)
    destino = Column(String(200), nullable=True)
    contraparte = Column(String(255), nullable=True)
    otros = Column(JSON, nullable=True)  # the extra columns of the report, by name (`columnas.EXTRAS`)

    __table_args__ = (Index("ix_mp_transferencias_sentido_mp_id", "sentido", "mp_id"),)
