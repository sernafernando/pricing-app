"""The stored ML PDF of the Flex comercial labels of one print batch (handoffs/etiquetas-flex-comercial-pdf-tarea.md).

One row per print batch that printed Flex shipments with a business address: an Etiquetas ML print
(`impresion_id`) or a ZIP uploaded to Envíos Flex (`upload_batch_id`). `shipment_ids` are its comercial shipments
only. The worker fetches their label PDF from ML (`response_type=pdf`, 50 per call), merges it into one file under
`ETIQUETAS_PDF_DIR` and sets `estado`:

- `pendiente`: waiting for the worker, or retrying after a failure (`intentos`, `proximo_intento_at`, `error`);
- `listo`: the file is stored (`path_archivo`); `faltantes` are the shipments ML no longer rendered;
- `fallo`: every attempt failed, `error` says why;
- `reusa`: every comercial shipment of this batch is already in the PDF `reusa_id` (a reprint, or a ZIP of labels
  printed from Etiquetas ML): nothing is fetched again, the download is that PDF.
"""

import uuid

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func

from app.core.database import Base

PENDIENTE = "pendiente"
LISTO = "listo"
FALLO = "fallo"
REUSA = "reusa"
ESTADOS = (PENDIENTE, LISTO, FALLO, REUSA)


class EtiquetaPdf(Base):
    __tablename__ = "etiquetas_pdf"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    impresion_id = Column(
        UUID(as_uuid=True), ForeignKey("preparacion_impresiones.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    upload_batch_id = Column(UUID(as_uuid=True), nullable=True, unique=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    nombre_archivo = Column(String(255), nullable=True)  # the uploaded ZIP's name
    shipment_ids = Column(JSONB, nullable=False)  # list[str]: the comercial shipments of the batch
    estado = Column(String(20), nullable=False, server_default=text("'pendiente'"), default=PENDIENTE)
    reusa_id = Column(UUID(as_uuid=True), ForeignKey("etiquetas_pdf.id", ondelete="SET NULL"), nullable=True)
    intentos = Column(Integer, nullable=False, server_default=text("0"), default=0)
    proximo_intento_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    error = Column(Text, nullable=True)
    faltantes = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    path_archivo = Column(String(500), nullable=True)  # relative to ETIQUETAS_PDF_DIR
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_etiquetas_pdf_estado"),
        Index("ix_etiquetas_pdf_pendientes", "proximo_intento_at", postgresql_where=text("estado = 'pendiente'")),
        Index("ix_etiquetas_pdf_created_at", "created_at"),
    )
