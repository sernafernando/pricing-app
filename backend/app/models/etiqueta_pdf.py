"""A stored ML PDF of Flex labels.

Today every row comes from Envíos Flex → "Generar PDF" (`services/preparacion_etiquetas/pdf_comerciales.generar`): the
labels of one mensajería and one address type, `listo` with its file (`path_archivo`, relative to
`ETIQUETAS_PDF_DIR`) and `faltantes`, the labels ML did not return; `impresion_id` and `upload_batch_id` are NULL.

Rows with an `impresion_id` or an `upload_batch_id` are the automatic per-print / per-ZIP PDF of #2741 (removed 17/12,
code on the branch `archive/etiquetas-pdf-zip`): history only. Their `pendiente` / `fallo` / `reusa` states and retry
columns are not processed anymore; nothing reads those rows.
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
    faltantes = Column(JSONB, nullable=False, server_default=text("'[]'"), default=list)
    path_archivo = Column(String(500), nullable=True)  # relative to ETIQUETAS_PDF_DIR
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_etiquetas_pdf_estado"),
        Index("ix_etiquetas_pdf_pendientes", "proximo_intento_at", postgresql_where=text("estado = 'pendiente'")),
        Index("ix_etiquetas_pdf_created_at", "created_at"),
    )
