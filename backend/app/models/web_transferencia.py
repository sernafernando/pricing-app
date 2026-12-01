"""Web Transferencia follows Clásica (web-transf-congruente): change log and recompute state.

`WebTransferenciaCambio`: one row per Web Transferencia price the recompute changed — the backup of the old price and
the inputs it was computed with. `WebTransferenciaEstado`: the inputs the last full recompute used (see
`app.services.web_transferencia`). Migration `20261201_web_transf_sigue_clasica`.
"""

from sqlalchemy import BigInteger, Column, DateTime, Integer, Numeric, String
from sqlalchemy.sql import func

from app.core.database import Base


class WebTransferenciaCambio(Base):
    __tablename__ = "web_transferencia_cambios"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    item_id = Column(Integer, nullable=False, index=True)
    lote_id = Column(String(36), nullable=False, index=True)
    motivo = Column(String(40), nullable=False)
    precio_anterior = Column(Numeric(15, 2))
    precio_nuevo = Column(Numeric(15, 2), nullable=False)
    markup_web_anterior = Column(Numeric(10, 2))
    markup_web_nuevo = Column(Numeric(10, 2))
    markup_clasica = Column(Numeric(10, 2))
    porcentaje_markup_web = Column(Numeric(5, 2), nullable=False)
    piso = Column(Numeric(6, 2))
    redondeo = Column(Integer, nullable=False)
    costo_ars = Column(Numeric(18, 2), nullable=False)
    tipo_cambio = Column(Numeric(12, 4))
    usuario_id = Column(Integer)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)


class WebTransferenciaEstado(Base):
    __tablename__ = "web_transferencia_estado"

    clave = Column(String(40), primary_key=True)
    firma = Column(String(255), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
