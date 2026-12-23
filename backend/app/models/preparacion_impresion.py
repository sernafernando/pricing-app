"""The print log of Preparación → Etiquetas ML and its per-shipment claims (etiquetas-preset-log-duplicada S2, S3).

`preparacion_impresiones`: one row per `POST /preparacion/etiquetas-ml/imprimir` that passed validation: who printed,
when, the mode (lote / selección / individual), whether it was an explicit reprint, the shipping type, the exact tab
filters and preset the client sent, the date chosen in the modal, the shipments asked and the ones ML printed.

`preparacion_impresion_envios`: one row per shipment of a print. It is the server-side guard against a duplicate
label: the partial unique index on `shipment_id WHERE reimpresion = false` lets a shipment be claimed by a non-reprint
only once, ever, whatever the ingestion sync lag, the number of users or the number of clicks. A claim starts as
`pendiente` (committed before the ML download) and becomes `impreso` when ML returned its label bytes; a claim whose
label did not come back is deleted, and a `pendiente` claim older than the stale window can be taken over (a request
that died mid-download). Reprints insert `reimpresion = true` rows, which the index does not restrict.
"""

import uuid

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func

from app.core.database import Base

MODOS = ("lote", "seleccion", "individual")
PENDIENTE = "pendiente"
IMPRESO = "impreso"
ESTADOS = (PENDIENTE, IMPRESO)


class PreparacionImpresion(Base):
    __tablename__ = "preparacion_impresiones"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # RESTRICT: an audit log never disappears with a user (users are deactivated, not deleted).
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    modo = Column(String(20), nullable=False)
    reimpresion = Column(Boolean, nullable=False, server_default=false(), default=False)
    tipo = Column(String(20), nullable=False)
    filtros = Column(JSONB, nullable=False)  # the tab filters and preset exactly as the client sent them
    fecha_envio = Column(Date, nullable=True)  # the date chosen in the "¿Para cuándo?" modal
    shipment_ids = Column(JSONB, nullable=False)  # list[str]: the shipments asked
    # list[str]: the shipments whose label bytes ML returned. No server default: SQLite create_all builds this model too.
    impresos = Column(JSONB, nullable=False, default=list)


class PreparacionImpresionEnvio(Base):
    __tablename__ = "preparacion_impresion_envios"

    id = Column(Integer, primary_key=True)
    impresion_id = Column(
        UUID(as_uuid=True), ForeignKey("preparacion_impresiones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    shipment_id = Column(String(50), nullable=False)
    reimpresion = Column(Boolean, nullable=False)
    estado = Column(String(20), nullable=False, server_default=text("'pendiente'"))
    claimed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index(
            "uq_preparacion_impresion_envios_shipment_no_reimpresion",
            "shipment_id",
            unique=True,
            postgresql_where=text("reimpresion = false"),
        ),
        Index("ix_preparacion_impresion_envios_shipment_id", "shipment_id"),
    )
