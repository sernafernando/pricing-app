"""A print batch of Preparación → Etiquetas ML (etiquetas-presets-mensajeria S6).

`POST /preparacion/etiquetas-ml/imprimir` records one when ML gives back labels: the exact shipments printed, who
printed them, and until when the batch is valid. Assigning the active preset's mensajería takes only a batch id and
works on that batch's own shipments, so it never touches a shipment that was not printed. A batch is single-use
(assigning deletes it), belongs to the user who printed, and expires after a short time. Expired batches are deleted
whenever a new one is recorded, so the table does not grow.
"""

import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func

from app.core.database import Base


class PreparacionImpresionLote(Base):
    __tablename__ = "preparacion_impresion_lotes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    shipment_ids = Column(JSONB, nullable=False)  # list[str]: the shipments ML printed in this batch
    # list[str]: the ones this print loaded into Envíos Flex, still waiting for the "¿Para cuándo?" date
    # (etiquetas-fecha-lote S2-S4); emptied when the date is assigned.
    pendientes_fecha = Column(JSONB, nullable=False, server_default="[]", default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expira_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_preparacion_impresion_lotes_expira_at", "expira_at"),)
