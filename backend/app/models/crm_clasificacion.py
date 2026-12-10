"""CRM D4a 2b (handoffs/crm-d4-plan.md §9): the seller's class of each item of their day, an Anura call or a WhatsApp
conversation (one chat on one day). The day's classified counters are counts of these rows, never typed."""

from sqlalchemy import BigInteger, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy import UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base

LLAMADA = "llamada"
WHATSAPP = "whatsapp"
ORIGENES = (LLAMADA, WHATSAPP)
# The five classes of Rediseño L3, in the screen's order; each one is a counter of the day.
TIPOS = ("contacto_efectivo", "prospecto_nuevo", "cotizacion", "seguimiento", "incidente")
# Owner L5: an unanswered WhatsApp chat that needed no answer (thanks/ok, spam, noise). Not a class: it counts for
# nothing and only takes the chat out of the pending items and out of response time.
NO_CORRESPONDIA = "no_correspondia"
MARCAS = TIPOS + (NO_CORRESPONDIA,)


class CrmClasificacion(Base):
    __tablename__ = "crm_clasificaciones"

    id = Column(Integer, primary_key=True)
    # RESTRICT: a seller's history outlives them; users are deactivated, not deleted.
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    fecha = Column(Date, nullable=False)  # the item's Buenos Aires day
    origen = Column(String(10), nullable=False)
    # CASCADE: an item gone upstream takes its class with it; the class means nothing without it.
    anura_llamada_id = Column(BigInteger, ForeignKey("anura_llamadas.id", ondelete="CASCADE"), nullable=True)
    whatsapp_chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), nullable=True)
    tipo = Column(String(20), nullable=False)
    cust_id = Column(Integer, nullable=True)
    clasificado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    clasificado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("anura_llamada_id", name="uq_crm_clasificaciones_llamada"),
        UniqueConstraint("whatsapp_chat_id", "fecha", name="uq_crm_clasificaciones_chat_fecha"),
        CheckConstraint(f"tipo IN ({', '.join(repr(t) for t in MARCAS)})", name="ck_crm_clasificaciones_tipo"),
        CheckConstraint(
            "(origen = 'llamada' AND anura_llamada_id IS NOT NULL AND whatsapp_chat_id IS NULL) OR "
            "(origen = 'whatsapp' AND whatsapp_chat_id IS NOT NULL AND anura_llamada_id IS NULL)",
            name="ck_crm_clasificaciones_origen",
        ),
        CheckConstraint(
            f"tipo <> '{NO_CORRESPONDIA}' OR origen = 'whatsapp'",
            name="ck_crm_clasificaciones_no_correspondia_whatsapp",
        ),
        Index("ix_crm_clasificaciones_usuario_fecha", "usuario_id", "fecha"),
    )
