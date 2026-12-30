"""CRM D4a 2b (handoffs/crm-d4-plan.md §9): the seller's class of each item of their day, an Anura call or a WhatsApp
conversation (one chat on one day). The day's classified counters are counts of these rows, never typed."""

from sqlalchemy import BigInteger, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy import UniqueConstraint, text
from sqlalchemy.sql import func

from app.core.database import Base

LLAMADA = "llamada"
WHATSAPP = "whatsapp"
MAIL = "mail"  # a customer's mail thread (mail-imap E6): only closed "Listo", never classified
ORIGENES = (LLAMADA, WHATSAPP, MAIL)
# The five classes of Rediseño L3, in the screen's order; each one is a counter of the day.
TIPOS = ("contacto_efectivo", "prospecto_nuevo", "cotizacion", "seguimiento", "incidente")
# Owner L5: an unanswered WhatsApp chat that needed no answer (thanks/ok, spam, noise). Not a class: it counts for
# nothing and only takes the chat out of the pending items and out of response time.
NO_CORRESPONDIA = "no_correspondia"  # shown as "Listo (no requiere respuesta)"
# Owner (2026-12-11): an unanswered chat the seller answered by mail instead. It leaves the pending items too, and the
# team view counts it apart ("respondidas por mail"), so it is not hidden work.
CONTACTADO_MAIL = "contactado_mail"
# The marks that close a chat without a WhatsApp reply. Shared by Mi día and the WhatsApp inbox: a mark newer than the
# customer's last message takes the chat out of "sin responder" everywhere; a new message reopens it. A chat's day has
# at most one class (per seller, when it was lent that day) and at most one mark, in separate rows: a query by chat and day must say which one it wants.
CIERRES = (NO_CORRESPONDIA, CONTACTADO_MAIL)
MARCAS = TIPOS + CIERRES
_ES_CIERRE = f"tipo IN ({', '.join(repr(t) for t in CIERRES)})"
_ES_CLASE = f"tipo NOT IN ({', '.join(repr(t) for t in CIERRES)})"


def _uno_por_chat_y_dia(nombre: str, cuales: str, *de_quien: str) -> Index:
    donde = text(cuales)
    return Index(
        nombre, "whatsapp_chat_id", "fecha", *de_quien, unique=True, postgresql_where=donde, sqlite_where=donde
    )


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
    # A mail item is its thread's first received mail of the day (20270136_mail_envios).
    mail_mensaje_id = Column(
        BigInteger().with_variant(Integer, "sqlite"), ForeignKey("mail_mensajes.id", ondelete="CASCADE"), nullable=True
    )
    tipo = Column(String(20), nullable=False)
    cust_id = Column(Integer, nullable=True)
    clasificado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    clasificado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("anura_llamada_id", name="uq_crm_clasificaciones_llamada"),
        # A class each: a chat lent in the middle of a day has a conversation of both sellers.
        _uno_por_chat_y_dia("uq_crm_clasificaciones_chat_fecha_clase", _ES_CLASE, "usuario_id"),
        _uno_por_chat_y_dia("uq_crm_clasificaciones_chat_fecha_cierre", _ES_CIERRE),
        UniqueConstraint("mail_mensaje_id", "fecha", name="uq_crm_clasificaciones_mail_fecha"),
        CheckConstraint(f"tipo IN ({', '.join(repr(t) for t in MARCAS)})", name="ck_crm_clasificaciones_tipo"),
        CheckConstraint(
            "(origen = 'llamada' AND anura_llamada_id IS NOT NULL AND whatsapp_chat_id IS NULL "
            "AND mail_mensaje_id IS NULL) OR "
            "(origen = 'whatsapp' AND whatsapp_chat_id IS NOT NULL AND anura_llamada_id IS NULL "
            "AND mail_mensaje_id IS NULL) OR "
            "(origen = 'mail' AND mail_mensaje_id IS NOT NULL AND anura_llamada_id IS NULL AND whatsapp_chat_id IS NULL)",
            name="ck_crm_clasificaciones_origen",
        ),
        CheckConstraint(
            f"tipo NOT IN ({', '.join(repr(t) for t in CIERRES)}) OR origen IN ('whatsapp', 'mail')",
            name="ck_crm_clasificaciones_cierre_whatsapp",
        ),
        CheckConstraint(f"origen <> 'mail' OR tipo = '{NO_CORRESPONDIA}'", name="ck_crm_clasificaciones_mail_listo"),
        Index("ix_crm_clasificaciones_usuario_fecha", "usuario_id", "fecha"),
    )
