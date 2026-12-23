"""CRM D4a daily activity per seller (handoffs/crm-d4-plan.md §7): Daniela's ACTIVIDAD_DIARIA sheet, one row per
Pricing user and day: only what cannot be read elsewhere (reuniones, emails, observaciones). Day and month derive
from `fecha`; calls, conversations and their classes come from 2b."""

from sqlalchemy import CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base

SEGMENTOS = ("CF", "CORPO")
# Manual counters only (Rediseño L3/L4, plan §9): the classified ones and nuevos_clientes are derived from calls,
# WhatsApp conversations and invoices (2b), never typed.
CONTADORES = ("reuniones", "emails")


class CrmActividadDiaria(Base):
    __tablename__ = "crm_actividad_diaria"

    id = Column(Integer, primary_key=True)
    # RESTRICT: a seller's history outlives them; users are deactivated, not deleted.
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True)
    fecha = Column(Date, nullable=False, index=True)
    segmento = Column(String(10), nullable=False)
    reuniones = Column(Integer, nullable=False, server_default="0", default=0)  # in-person meetings and visits
    emails = Column(Integer, nullable=False, server_default="0", default=0)  # typed by hand: no mailbox to read (L4)
    observaciones = Column(Text, nullable=True)
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        UniqueConstraint("usuario_id", "fecha", name="uq_crm_actividad_diaria_usuario_fecha"),
        CheckConstraint("segmento IN ('CF', 'CORPO')", name="ck_crm_actividad_diaria_segmento"),
        CheckConstraint(
            " AND ".join(f"{c} >= 0" for c in CONTADORES), name="ck_crm_actividad_diaria_contadores_no_negativos"
        ),
    )
